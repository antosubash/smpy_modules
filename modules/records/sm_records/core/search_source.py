"""Optional ``simple_module_search`` source for public Records.

STRICT PRIVACY BOUNDARY:
- Indexes ONLY ``RecordType.is_public == True`` and ``Record.status == PUBLISHED``
  and ``Record.is_deleted == False``.
- Non-public / private record types (e.g. user submissions, internal forms) are
  NEVER indexed.
- ``embeddable = False`` ALWAYS so record payloads are NEVER sent to external AI
  embedding models.
"""

from __future__ import annotations

import html
import logging
import re
from collections.abc import AsyncIterator, Iterator
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from simple_module_core.eventing.events import EventBus
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_records.contracts.events import (
    RecordCreated,
    RecordPurged,
    RecordRestored,
    RecordTrashed,
    RecordTypeChanged,
    RecordTypeDeleted,
    RecordTypeMoved,
    RecordUpdated,
)
from sm_records.core import constants
from sm_records.core.tenancy import tenant_scope
from sm_records.models import RecordStatus, RecordType, tables_for

if TYPE_CHECKING:
    from sm_search.contracts import SearchDocument, SearchSource

logger = logging.getLogger(__name__)

SOURCE_ID = "records"
SOURCE_LABEL = "Records"
SOURCE_LABEL_KEY = constants.MENU_GROUP_KEY_TYPES
_MAX_BODY_CHARS = 8_000
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_URL_RE = re.compile(r"^(?:https?://|mailto:|tel:|data:)", re.IGNORECASE)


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
            if isinstance(key, str) and key.startswith("sm_"):
                continue
            yield from _walk_strings(item)


def _extract_record_body(data: dict[str, Any] | None) -> str:
    if not isinstance(data, dict):
        return ""
    parts: list[str] = []
    total = 0
    for fragment in _walk_strings(data):
        parts.append(fragment)
        total += len(fragment) + 1
        if total >= _MAX_BODY_CHARS:
            break
    return "\n".join(parts)[:_MAX_BODY_CHARS].strip()


def record_to_document(rtype: RecordType, record: Any) -> SearchDocument:
    """Convert a published public-type record into a keyword-only ``SearchDocument``."""
    from sm_search.contracts import SearchDocument

    title = (record.display_title or record.slug or record.uuid or "").strip()
    body = _extract_record_body(record.data)
    allowed_roles = tuple(str(r).strip() for r in (rtype.allowed_roles or ()) if str(r).strip())
    return SearchDocument(
        source_id=SOURCE_ID,
        doc_id=f"{rtype.key}:{record.uuid}",
        tenant_id=record.tenant_id,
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
        .where(
            col(RecordType.tenant_id) == tenant_id,
            col(RecordType.is_public).is_(True),
        )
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
    )


def register_search_source_if_installed(app: FastAPI) -> None:
    """Register the Records search source when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import register_search_source
    except ImportError:
        return
    register_search_source(app, build_search_source(), replace=True)


async def _enqueue(
    app: FastAPI, tenant_id: str, doc_id: str, action: str
) -> None:
    try:
        from sm_search.contracts import enqueue_delete, enqueue_reindex_source, enqueue_upsert
    except ImportError:
        return
    db_holder = getattr(getattr(app.state, "sm", None), "db", None)
    factory = getattr(db_holder, "session_factory", None)
    if factory is None:
        return
    try:
        async with factory() as db:
            if action == "reindex":
                await enqueue_reindex_source(db, tenant_id, SOURCE_ID)
            elif action == "delete":
                await enqueue_delete(db, tenant_id, SOURCE_ID, doc_id)
            else:
                await enqueue_upsert(db, tenant_id, SOURCE_ID, doc_id)
            await db.commit()
    except Exception as exc:
        logger.warning("records.search: failed to enqueue %s (%s)", doc_id or SOURCE_ID, exc)


def register_search_event_handlers(bus: EventBus, app: FastAPI | None) -> None:
    """Subscribe to ``sm_records.contracts.events.*`` to keep the search outbox in sync."""
    if app is None:
        return

    async def _on_upsert(event: RecordCreated | RecordUpdated | RecordRestored) -> None:
        await _enqueue(app, event.tenant_id, f"{event.type_key}:{event.uuid}", "upsert")

    async def _on_delete(event: RecordTrashed | RecordPurged) -> None:
        await _enqueue(app, event.tenant_id, f"{event.type_key}:{event.uuid}", "delete")

    async def _on_reindex(
        event: RecordTypeChanged | RecordTypeDeleted | RecordTypeMoved,
    ) -> None:
        await _enqueue(app, event.tenant_id, "", "reindex")

    for ev_cls in (RecordCreated, RecordUpdated, RecordRestored):
        bus.subscribe(ev_cls, _on_upsert)
    for ev_cls in (RecordTrashed, RecordPurged):
        bus.subscribe(ev_cls, _on_delete)
    for ev_cls in (RecordTypeChanged, RecordTypeDeleted, RecordTypeMoved):
        bus.subscribe(ev_cls, _on_reindex)
