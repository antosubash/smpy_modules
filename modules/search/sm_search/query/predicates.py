"""SQL predicate builders and facet computation for ``sm_search.query``."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from types import SimpleNamespace
from typing import Any

from simple_module_core.access.permissions import grants
from simple_module_db.queries.search import LIKE_ESCAPE_CHAR, like_contains_pattern
from sqlalchemy import Text, and_, bindparam, case, cast, false, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.contracts.types import SearchHit, SearchSource, SourceFacet
from sm_search.core import constants
from sm_search.models.document import SearchDocumentRow
from sm_search.query.sanitize import build_snippet, tokenize_query


def is_postgres(db: AsyncSession) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def keyword_match(db: AsyncSession, query: str) -> tuple[Any | None, Any]:
    """Return ``(where_clause, score_expr)`` for ``query`` (parameterized, dialect-safe)."""
    if not query:
        return None, func.coalesce(col(SearchDocumentRow.id), 0) * 0.0
    if is_postgres(db):
        tsq = func.websearch_to_tsquery("simple", bindparam("sm_search_q", query))
        return (
            col(SearchDocumentRow.search_vector).op("@@")(tsq),
            func.ts_rank_cd(col(SearchDocumentRow.search_vector), tsq),
        )
    tokens = tokenize_query(query)
    if not tokens:
        return None, func.coalesce(col(SearchDocumentRow.id), 0) * 0.0
    token_clauses = []
    score_terms = []
    for tok in tokens:
        pat = like_contains_pattern(tok)
        title_hit = col(SearchDocumentRow.title).ilike(pat, escape=LIKE_ESCAPE_CHAR)
        summary_hit = col(SearchDocumentRow.summary).ilike(pat, escape=LIKE_ESCAPE_CHAR)
        body_hit = col(SearchDocumentRow.body).ilike(pat, escape=LIKE_ESCAPE_CHAR)
        token_clauses.append(or_(title_hit, summary_hit, body_hit))
        score_terms.append(
            case((title_hit, 3.0), (summary_hit, 2.0), (body_hit, 1.0), else_=0.0)
        )
    total_score = score_terms[0]
    for term in score_terms[1:]:
        total_score = total_score + term
    return and_(*token_clauses), total_score


def has_any_permission(held: Iterable[str], required: Sequence[str]) -> bool:
    held_set = set(held)
    return any(grants(held_set, perm) for perm in required)


def row_to_hit(row: SearchDocumentRow, query: str, score: float) -> SearchHit:
    return SearchHit(
        source_id=row.source_id,
        doc_id=row.doc_id,
        locale=row.locale,
        title=row.title,
        snippet=build_snippet(row.title, row.summary, row.body, query),
        url=row.url,
        admin_url=row.admin_url,
        visibility=row.visibility,
        is_published=row.is_published,
        score=round(float(score), 6),
        facets=dict(row.facets) if isinstance(row.facets, dict) else {},
        sort_date=row.sort_date,
    )


async def compute_facets(
    db: AsyncSession,
    base_predicate: Any,
    source_map: dict[str, SearchSource],
) -> tuple[SourceFacet, ...]:
    """Compute source facet counts from the exact same authorized SQL predicate."""
    rows = (
        await db.execute(
            select(
                col(SearchDocumentRow.source_id),
                func.count(col(SearchDocumentRow.id)),
            )
            .where(base_predicate)
            .group_by(col(SearchDocumentRow.source_id))
        )
    ).all()
    counts = {str(sid): int(cnt) for sid, cnt in rows}
    facets: list[SourceFacet] = []
    for sid, cnt in sorted(counts.items()):
        src = source_map.get(sid)
        facets.append(
            SourceFacet(
                source_id=sid,
                label=src.label if src is not None else sid,
                label_key=src.label_key if src is not None else "",
                count=cnt,
            )
        )
    return tuple(facets)


def public_predicates(
    tenant_id: str,
    *,
    locale: str = "",
    source_ids: Sequence[str] | None = None,
) -> tuple[Any, Any]:
    """Return ``(authorized_predicate, facet_predicate)`` for public site search."""
    clauses: list[Any] = [
        col(SearchDocumentRow.tenant_id) == tenant_id,
        col(SearchDocumentRow.visibility) == constants.VISIBILITY_PUBLIC,
        col(SearchDocumentRow.is_published).is_(True),
        col(SearchDocumentRow.index_in_search).is_(True),
    ]
    clean_locale = locale.strip()
    if clean_locale:
        clauses.append(
            or_(
                col(SearchDocumentRow.locale) == clean_locale,
                col(SearchDocumentRow.locale) == "",
            )
        )
    facet_predicate = and_(*clauses)
    if source_ids:
        clauses.append(col(SearchDocumentRow.source_id).in_(list(source_ids)))
    return and_(*clauses), facet_predicate


def _principal_user_id(principal: Any) -> str | None:
    if principal is None:
        return None
    for attr in ("user_id", "id"):
        val = getattr(principal, attr, None)
        if val is not None:
            text = str(val).strip()
            if text:
                return text
    return None


def _principal_roles(principal: Any) -> set[str]:
    if principal is None:
        return set()
    roles: set[str] = set()
    raw_roles = getattr(principal, "roles", None)
    if raw_roles is not None and not isinstance(raw_roles, (str, bytes)):
        for item in raw_roles:
            name = getattr(item, "name", item)
            if isinstance(name, str) and name.strip():
                roles.add(name.strip())
    single_role = getattr(principal, "role", None)
    if isinstance(single_role, str) and single_role.strip():
        roles.add(single_role.strip())
    return roles


def _required_permission_clause(held: set[str]) -> Any | None:
    """Enforce document-level ``required_permission`` in SQL (fail-closed)."""
    if "*" in held:
        return None
    clauses: list[Any] = [
        col(SearchDocumentRow.required_permission).is_(None),
        col(SearchDocumentRow.required_permission) == "",
    ]
    exact = sorted(p for p in held if "*" not in p)
    if exact:
        clauses.append(col(SearchDocumentRow.required_permission).in_(exact))
    for perm in sorted(held):
        if perm.endswith(".*"):
            prefix = perm[:-1]
            clauses.append(
                col(SearchDocumentRow.required_permission).startswith(prefix, autoescape=True)
            )
    return or_(*clauses)


def _default_document_acl_clauses(principal: Any, *, is_pg: bool = False) -> list[Any]:
    """Fail-closed document-level ``visibility`` and ``allowed_roles`` SQL filters."""
    clauses: list[Any] = []
    uid = _principal_user_id(principal)
    if uid is not None:
        clauses.append(
            or_(
                col(SearchDocumentRow.visibility) != constants.VISIBILITY_PRIVATE,
                col(SearchDocumentRow.owner_id) == uid,
            )
        )
    else:
        clauses.append(col(SearchDocumentRow.visibility) != constants.VISIBILITY_PRIVATE)

    roles_text = cast(col(SearchDocumentRow.allowed_roles), Text)
    role_clauses: list[Any] = [
        col(SearchDocumentRow.allowed_roles).is_(None),
        func.replace(roles_text, " ", "") == "[]",
    ]
    roles_list = sorted(_principal_roles(principal))
    if roles_list:
        bind_roles = bindparam("sm_search_roles", roles_list, expanding=True, unique=True)
        if is_pg:
            role_match = text(
                "EXISTS (SELECT 1 FROM jsonb_array_elements_text("
                "CAST(search_documents.allowed_roles AS jsonb)) AS sm_role(val) "
                "WHERE sm_role.val IN :sm_search_roles)"
            ).bindparams(bind_roles)
        else:
            role_match = text(
                "EXISTS (SELECT 1 FROM json_each(search_documents.allowed_roles) "
                "WHERE json_each.value IN :sm_search_roles)"
            ).bindparams(bind_roles)
        role_clauses.append(role_match)
    clauses.append(or_(*role_clauses))
    return clauses


def admin_predicates(
    tenant_id: str,
    sources: Sequence[SearchSource],
    permissions: Iterable[str],
    principal: Any,
    *,
    locale: str | None = None,
    status: str | None = None,
    source_ids: Sequence[str] | None = None,
    is_pg: bool = False,
) -> tuple[Any, Any] | None:
    """Return ``(authorized_predicate, facet_predicate)`` or ``None`` if no source is permitted."""
    held = set(permissions)
    req_perm_clause = _required_permission_clause(held)
    default_acl_clauses = _default_document_acl_clauses(principal, is_pg=is_pg)
    source_clauses: list[Any] = []
    permitted_ids: set[str] = set()

    for source in sources:
        if source.read_permissions:
            if not has_any_permission(held, source.read_permissions):
                continue
        elif not grants(held, constants.PERM_VIEW):
            continue
        permitted_ids.add(source.id)
        per_source: list[Any] = [col(SearchDocumentRow.source_id) == source.id]
        can_see_drafts = bool(source.draft_permissions) and has_any_permission(
            held, source.draft_permissions
        )
        if not can_see_drafts:
            per_source.append(col(SearchDocumentRow.is_published).is_(True))
        if req_perm_clause is not None:
            per_source.append(req_perm_clause)
        if source.sql_visibility_filter is not None:
            vis_principal = (
                principal
                if principal is None or hasattr(principal, "permissions")
                else SimpleNamespace(
                    user_id=_principal_user_id(principal),
                    id=getattr(principal, "id", None),
                    roles=_principal_roles(principal),
                    permissions=frozenset(held),
                )
            )
            vis_clause = source.sql_visibility_filter(vis_principal, SearchDocumentRow)
            if vis_clause is not None:
                per_source.append(vis_clause)
        else:
            per_source.extend(default_acl_clauses)
        source_clauses.append(and_(*per_source))

    if not source_clauses:
        return None

    base_clauses: list[Any] = [
        col(SearchDocumentRow.tenant_id) == tenant_id,
        or_(*source_clauses),
    ]
    if locale and locale.strip():
        base_clauses.append(col(SearchDocumentRow.locale) == locale.strip())
    if status == "published":
        base_clauses.append(col(SearchDocumentRow.is_published).is_(True))
    elif status == "draft":
        base_clauses.append(col(SearchDocumentRow.is_published).is_(False))

    facet_predicate = and_(*base_clauses)
    if source_ids:
        allowed_selected = [sid for sid in source_ids if sid in permitted_ids]
        if not allowed_selected:
            base_clauses.append(false())
        else:
            base_clauses.append(col(SearchDocumentRow.source_id).in_(allowed_selected))
    return and_(*base_clauses), facet_predicate
