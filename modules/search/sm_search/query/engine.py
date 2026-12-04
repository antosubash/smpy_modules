"""Fail-closed SQL query engine for public and admin search."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Literal

from simple_module_db.queries.search import LIKE_ESCAPE_CHAR, like_contains_pattern
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.contracts.types import SearchResponse, SearchSource
from sm_search.core import constants
from sm_search.core.settings import SearchSettings, current_settings
from sm_search.core.tenancy import tenant_scope
from sm_search.models.document import SearchDocumentRow
from sm_search.query.hybrid import try_hybrid_page
from sm_search.query.predicates import (
    admin_predicates,
    compute_facets,
    is_postgres,
    keyword_match,
    public_predicates,
    row_to_hit,
)
from sm_search.query.sanitize import clean_query


async def _execute_search(
    db: AsyncSession,
    tenant_id: str,
    query: str,
    authorized_predicate: Any,
    facet_predicate: Any,
    source_map: dict[str, SearchSource],
    *,
    sort: str = "relevance",
    limit: int = constants.DEFAULT_LIMIT,
    offset: int = 0,
    settings: SearchSettings | None = None,
) -> SearchResponse:
    cfg = settings or current_settings()
    clamped_limit = max(1, min(limit, constants.MAX_LIMIT))
    clamped_offset = max(0, offset)
    kw_clause, score_expr = keyword_match(db, query)

    full_predicate = (
        and_(authorized_predicate, kw_clause) if kw_clause is not None else authorized_predicate
    )
    facet_full = and_(facet_predicate, kw_clause) if kw_clause is not None else facet_predicate

    with tenant_scope(tenant_id):
        facets = await compute_facets(db, facet_full, source_map)
        total = int(
            (
                await db.execute(
                    select(func.count(col(SearchDocumentRow.id))).where(full_predicate)
                )
            ).scalar_one()
        )
        if cfg.semantic_enabled and query and sort == "relevance":
            hybrid_resp = await try_hybrid_page(
                db,
                tenant_id,
                query,
                authorized_predicate,
                full_predicate,
                score_expr,
                total,
                clamped_limit,
                clamped_offset,
                facets,
            )
            if hybrid_resp is not None:
                return hybrid_resp

        if sort == "sort_date":
            order_by = (
                col(SearchDocumentRow.sort_date).desc().nulls_last(),
                col(SearchDocumentRow.id).desc(),
            )
        elif sort == "title":
            order_by = (col(SearchDocumentRow.title).asc(), col(SearchDocumentRow.id).desc())
        else:
            order_by = (
                score_expr.desc(),
                col(SearchDocumentRow.sort_date).desc().nulls_last(),
                col(SearchDocumentRow.id).desc(),
            )

        rows = (
            await db.execute(
                select(SearchDocumentRow, score_expr.label("_score"))
                .where(full_predicate)
                .order_by(*order_by)
                .offset(clamped_offset)
                .limit(clamped_limit)
            )
        ).all()

    mode: Literal["keyword", "hybrid"] = "keyword"
    hits = tuple(row_to_hit(row, query, float(score or 0.0)) for row, score in rows)
    return SearchResponse(
        query=query,
        total=total,
        limit=clamped_limit,
        offset=clamped_offset,
        mode=mode,
        hits=hits,
        facets=facets,
    )


async def search_public(
    db: AsyncSession,
    tenant_id: str,
    raw_query: str | None,
    sources: Sequence[SearchSource],
    *,
    locale: str = "",
    source_ids: Sequence[str] | None = None,
    limit: int = constants.DEFAULT_LIMIT,
    offset: int = 0,
    settings: SearchSettings | None = None,
) -> SearchResponse:
    """Public site search: strictly tenant-bound, public, published, indexable docs."""
    query = clean_query(raw_query)
    auth_pred, facet_pred = public_predicates(tenant_id, locale=locale, source_ids=source_ids)
    return await _execute_search(
        db,
        tenant_id,
        query,
        auth_pred,
        facet_pred,
        {s.id: s for s in sources},
        limit=limit,
        offset=offset,
        settings=settings,
    )


async def search_admin(
    db: AsyncSession,
    tenant_id: str,
    raw_query: str | None,
    sources: Sequence[SearchSource],
    permissions: Iterable[str],
    principal: Any,
    *,
    locale: str | None = None,
    status: str | None = None,
    source_ids: Sequence[str] | None = None,
    sort: str = "relevance",
    limit: int = constants.DEFAULT_LIMIT,
    offset: int = 0,
    settings: SearchSettings | None = None,
) -> SearchResponse:
    """Admin console search: SQL-enforced per-source read/draft/visibility authorization."""
    query = clean_query(raw_query)
    preds = admin_predicates(
        tenant_id,
        sources,
        permissions,
        principal,
        locale=locale,
        status=status,
        source_ids=source_ids,
        is_pg=is_postgres(db),
    )
    if preds is None:
        return SearchResponse(
            query=query,
            total=0,
            limit=max(1, min(limit, constants.MAX_LIMIT)),
            offset=max(0, offset),
            mode="keyword",
            hits=(),
            facets=(),
        )
    auth_pred, facet_pred = preds
    return await _execute_search(
        db,
        tenant_id,
        query,
        auth_pred,
        facet_pred,
        {s.id: s for s in sources},
        sort=sort,
        limit=limit,
        offset=offset,
        settings=settings,
    )


async def suggest_public(
    db: AsyncSession,
    tenant_id: str,
    raw_query: str | None,
    *,
    locale: str = "",
    limit: int = constants.DEFAULT_SUGGEST_LIMIT,
) -> list[dict[str, Any]]:
    """Fast title suggestions from public, published, indexable rows only."""
    query = clean_query(raw_query)
    if not query:
        return []
    clamped = max(1, min(limit, constants.MAX_SUGGEST_LIMIT))
    pat = like_contains_pattern(query)
    clauses: list[Any] = [
        col(SearchDocumentRow.tenant_id) == tenant_id,
        col(SearchDocumentRow.visibility) == constants.VISIBILITY_PUBLIC,
        col(SearchDocumentRow.is_published).is_(True),
        col(SearchDocumentRow.index_in_search).is_(True),
        col(SearchDocumentRow.title).ilike(pat, escape=LIKE_ESCAPE_CHAR),
    ]
    if locale.strip():
        clauses.append(
            or_(
                col(SearchDocumentRow.locale) == locale.strip(),
                col(SearchDocumentRow.locale) == "",
            )
        )
    with tenant_scope(tenant_id):
        rows = (
            await db.execute(
                select(
                    col(SearchDocumentRow.source_id),
                    col(SearchDocumentRow.doc_id),
                    col(SearchDocumentRow.title),
                    col(SearchDocumentRow.url),
                    col(SearchDocumentRow.locale),
                )
                .where(and_(*clauses))
                .order_by(col(SearchDocumentRow.title).asc())
                .limit(clamped)
            )
        ).all()
    return [
        {"source_id": sid, "doc_id": did, "title": title, "url": url, "locale": loc}
        for sid, did, title, url, loc in rows
    ]
