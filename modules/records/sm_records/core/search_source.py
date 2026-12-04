"""Optional ``simple_module_search`` source for public Records.

STRICT PRIVACY BOUNDARY:
- Indexes ONLY ``RecordType.is_public == True`` and ``Record.status == PUBLISHED``
  and ``Record.is_deleted == False``.
- Indexes ONLY declared non-system ``RecordType.fields`` (never ``_orphaned``
  retained deleted fields or ``sm_*`` system fields).
- ``embeddable = False`` ALWAYS so record payloads are NEVER sent to external AI
  embedding models.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import AsyncIterator, Iterator
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from sqlalchemy import Text, cast, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_records.core import constants
from sm_records.core.search_sync import SOURCE_ID, register_search_event_handlers
from sm_records.core.tenancy import tenant_scope
from sm_records.models import RecordStatus, RecordType, tables_for
from sm_records.records.services._access import type_grants

if TYPE_CHECKING:
    from sm_search.contracts import SearchDocument, SearchSource

__all__ = [
    "SOURCE_ID",
    "SOURCE_LABEL",
    "SOURCE_LABEL_KEY",
    "build_search_source",
    "get_record_documents",
    "iter_record_documents",
    "record_sql_visibility_filter",
    "record_to_document",
    "register_search_event_handlers",
    "register_search_source_if_installed",
]

SOURCE_LABEL = "Records"
SOURCE_LABEL_KEY = constants.MENU_GROUP_KEY_TYPES
_MAX_BODY_CHARS = 8_000
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_URL_RE = re.compile(r"^(?:https?://|mailto:|tel:|data:)", re.IGNORECASE)
_ORPHANED_KEY = "_orphaned"


def _declared_field_keys(rtype: RecordType) -> set[str]:
    keys: set[str] = set()
    for field in rtype.fields or ():
        if isinstance(field, dict):
            key = field.get("key")
            if isinstance(key, str) and key and key != _ORPHANED_KEY and not key.startswith("sm_"):
                keys.add(key)
    return keys


def _walk_strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        text = value.strip()
        if not text or _URL_RE.match(text):
            return
        if "<" in text and ">" in text:
            text = _HTML_TAG_RE.sub(" ", text)
        cleaned = _WS_RE.sub(" ", html.unescape(text)).strip()
        if cleaned:
            yield cleaned
    elif isinstance(value, list):
        for item in value:
            yield from _walk_strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and (key == _ORPHANED_KEY or key.startswith("sm_")):
                continue
            yield from _walk_strings(item)


def _extract_record_body(rtype: RecordType, data: dict[str, Any] | None) -> str:
    """Extract plain text ONLY from declared non-system fields (never ``_orphaned``)."""
    if not isinstance(data, dict):
        return ""
    allowed = _declared_field_keys(rtype)
    if not allowed:
        return ""
    parts: list[str] = []
    total = 0
    for key, val in data.items():
        if key not in allowed:
            continue
        for fragment in _walk_strings(val):
            parts.append(fragment)
            total += len(fragment) + 1
            if total >= _MAX_BODY_CHARS:
                break
        if total >= _MAX_BODY_CHARS:
            break
    return "\n".join(parts)[:_MAX_BODY_CHARS].strip()


def record_to_document(rtype: RecordType, record: Any) -> SearchDocument:
    """Convert a published public-type record into a keyword-only ``SearchDocument``."""
    from sm_search.contracts import SearchDocument

    title = (record.display_title or record.slug or record.uuid or "").strip()
    body = _extract_record_body(rtype, record.data)
    allowed_roles = tuple(str(r).strip() for r in (rtype.allowed_roles or ()) if str(r).strip())
    return SearchDocument(
        source_id=SOURCE_ID,
        doc_id=f"{rtype.key}:{record.uuid}",
        tenant_id=record.tenant_id or "",
        locale=record.locale or "",
        title=title,
        summary="",
        body=body,
        url="",
        admin_url=f"{constants.VIEW_PREFIX}/{rtype.key}/{record.uuid}",
        visibility="public",
        is_published=True,
        index_in_search=True,
        owner_id=None,
        allowed_roles=allowed_roles,
        facets={
            "type": rtype.key,
            "type_label": rtype.label,
            "locale": record.locale or "",
        },
        sort_date=record.published_at or record.updated_at or record.created_at,
        embeddable=False,
    )


async def iter_record_documents(
    db: AsyncSession, tenant_id: str
) -> AsyncIterator[SearchDocument]:
    """Stream published, non-deleted records belonging to ``is_public == True`` record types."""
    type_stmt = (
        select(RecordType)
        .where(col(RecordType.tenant_id) == tenant_id, col(RecordType.is_public).is_(True))
        .order_by(col(RecordType.id).asc())
    )
    with tenant_scope(tenant_id):
        rtypes = list((await db.execute(type_stmt)).scalars().all())
        for rtype in rtypes:
            if rtype.id is None:
                continue
            record_cls = tables_for(rtype).record
            rec_stmt = (
                select(record_cls)
                .where(
                    col(record_cls.type_id) == rtype.id,
                    col(record_cls.tenant_id) == tenant_id,
                    col(record_cls.status) == RecordStatus.PUBLISHED,
                    col(record_cls.is_deleted).is_(False),
                )
                .order_by(col(record_cls.id).asc())
            )
            records = list((await db.execute(rec_stmt)).scalars().all())
            for rec in records:
                yield record_to_document(rtype, rec)


async def get_record_documents(
    db: AsyncSession, tenant_id: str, doc_id: str
) -> list[SearchDocument]:
    """Return ``[SearchDocument]`` for ``"{type_key}:{uuid}"`` if public & published."""
    if ":" not in doc_id:
        return []
    type_key, rec_uuid = doc_id.split(":", 1)
    if not type_key or not rec_uuid:
        return []
    type_stmt = select(RecordType).where(
        col(RecordType.tenant_id) == tenant_id,
        col(RecordType.key) == type_key,
        col(RecordType.is_public).is_(True),
    )
    with tenant_scope(tenant_id):
        rtype = (await db.execute(type_stmt)).scalars().first()
        if rtype is None or rtype.id is None:
            return []
        record_cls = tables_for(rtype).record
        rec_stmt = select(record_cls).where(
            col(record_cls.type_id) == rtype.id,
            col(record_cls.tenant_id) == tenant_id,
            col(record_cls.uuid) == rec_uuid,
            col(record_cls.status) == RecordStatus.PUBLISHED,
            col(record_cls.is_deleted).is_(False),
        )
        rec = (await db.execute(rec_stmt)).scalars().first()
    if rec is None:
        return []
    return [record_to_document(rtype, rec)]


def _principal_roles(principal: Any) -> set[str]:
    roles: set[str] = set()
    raw_roles = getattr(principal, "roles", None)
    if raw_roles is not None and not isinstance(raw_roles, (str, bytes)):
        for item in raw_roles:
            name = getattr(item, "name", item)
            if isinstance(name, str) and name.strip():
                roles.add(name.strip())
    single = getattr(principal, "role", None)
    if isinstance(single, str) and single.strip():
        roles.add(single.strip())
    return roles


def record_sql_visibility_filter(principal: Any, doc_model: Any) -> Any:
    """Enforce ``allowed_roles`` widened by explicit ``records.type.<key>`` grants in SQL."""
    compact_roles = func.replace(cast(col(doc_model.allowed_roles), Text), " ", "")
    clauses: list[Any] = [col(doc_model.allowed_roles).is_(None), compact_roles == "[]"]
    for role in sorted(_principal_roles(principal)):
        encoded = json.dumps(role)
        clauses.extend(
            (
                compact_roles.contains(f"[{encoded}]", autoescape=True),
                compact_roles.contains(f"[{encoded},", autoescape=True),
                compact_roles.contains(f",{encoded},", autoescape=True),
                compact_roles.contains(f",{encoded}]", autoescape=True),
            )
        )
    raw_perms = getattr(principal, "permissions", None) or ()
    for type_key in sorted(type_grants([str(p) for p in raw_perms])):
        clauses.append(col(doc_model.doc_id).startswith(f"{type_key}:", autoescape=True))
    return or_(*clauses)


def build_search_source() -> SearchSource:
    """Build the Records :class:`SearchSource` descriptor."""
    from sm_search.contracts import SearchSource

    return SearchSource(
        id=SOURCE_ID,
        label=SOURCE_LABEL,
        label_key=SOURCE_LABEL_KEY,
        searchable_fields=("title", "body"),
        filterable_fields=("type", "locale"),
        sortable_fields=("relevance", "sort_date", "title"),
        read_permissions=(constants.PERM_VIEW, constants.PERM_EDIT),
        draft_permissions=(),
        iter_documents=iter_record_documents,
        get_document=get_record_documents,
        sql_visibility_filter=record_sql_visibility_filter,
    )


def register_search_source_if_installed(app: FastAPI) -> None:
    """Register the Records search source when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import register_search_source
    except ImportError:
        return
    register_search_source(app, build_search_source(), replace=True)
