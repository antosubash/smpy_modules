"""Optional ``simple_module_search`` source for Events.

Soft-optional: imports from ``sm_search.contracts`` only inside helpers so
Events boots and serves normally when ``simple_module_search`` is absent.
"""

from __future__ import annotations

import html
import logging
import re
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from simple_module_core.eventing.events import EventBus
from sqlalchemy import String, cast, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_events.contracts.events import (
    EventCancelled,
    EventDeleted,
    EventPublished,
    EventReinstated,
    EventRescheduled,
    EventRestored,
    EventUnpublished,
    EventUpdated,
    OccurrenceSkipped,
)
from sm_events.core import constants
from sm_events.core import locales as event_locales
from sm_events.core.access import POLICY
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Calendar, Event, EventText, Visibility

if TYPE_CHECKING:
    from sm_search.contracts import SearchDocument, SearchSource

logger = logging.getLogger(__name__)

SOURCE_ID = "events"
SOURCE_LABEL = "Events"
SOURCE_LABEL_KEY = "events.menu.events"
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", raw)
    return _WS_RE.sub(" ", html.unescape(text)).strip()


def event_text_to_document(
    event: Event, text: EventText, calendar: Calendar
) -> SearchDocument:
    """Convert one ``(Event, EventText, Calendar)`` tuple into a zero-PII ``SearchDocument``."""
    from sm_search.contracts import SearchDocument

    is_published = (
        event.status == "published" and not event.is_deleted and not calendar.is_deleted
    )
    is_public = (
        is_published
        and calendar.visibility == Visibility.PUBLIC.value
        and not text.noindex
    )
    visibility = (
        "public"
        if is_public
        else ("internal" if calendar.visibility == Visibility.INTERNAL.value else "private")
    )
    body_parts = [
        _strip_html(text.summary),
        _strip_html(text.description),
        (event.venue_name or "").strip(),
        (event.address or "").strip(),
        (event.organiser or "").strip(),
    ]
    body = "\n".join(part for part in body_parts if part)
    public_url = (
        f"{event_locales.path_prefix(text.locale)}{constants.DEFAULT_PUBLIC_PREFIX}/{text.slug}"
        if is_public
        else ""
    )
    return SearchDocument(
        source_id=SOURCE_ID,
        doc_id=str(event.id),
        tenant_id=event.tenant_id or "",
        locale=text.locale or "",
        title=(text.title or "").strip(),
        summary=(text.summary or "").strip(),
        body=body,
        url=public_url,
        admin_url=f"{constants.VIEW_PREFIX}/events/{event.id}",
        visibility=visibility,
        is_published=is_published,
        index_in_search=not text.noindex,
        owner_id=None,
        facets={
            "status": event.status,
            "locale": text.locale or "",
            "calendar": calendar.slug,
            "attendance_mode": event.attendance_mode,
        },
        sort_date=event.starts_at,
        embeddable=is_public,
    )


async def iter_event_documents(
    db: AsyncSession, tenant_id: str
) -> AsyncIterator[SearchDocument]:
    """Stream all non-deleted ``Event`` / ``EventText`` documents for ``tenant_id``."""
    stmt = (
        select(Event, EventText, Calendar)
        .join(EventText, col(EventText.event_id) == col(Event.id))
        .join(Calendar, col(Calendar.id) == col(Event.calendar_id))
        .where(
            col(Event.tenant_id) == tenant_id,
            col(Event.is_deleted).is_(False),
            col(Calendar.is_deleted).is_(False),
        )
        .order_by(col(Event.starts_at).asc(), col(EventText.locale).asc())
    )
    with tenant_scope(tenant_id):
        rows = (await db.execute(stmt)).all()
    for event, text, calendar in rows:
        yield event_text_to_document(event, text, calendar)


async def get_event_documents(
    db: AsyncSession, tenant_id: str, doc_id: str
) -> list[SearchDocument]:
    """Return all locale ``SearchDocument`` rows for ``doc_id`` or ``[]`` if deleted/absent."""
    try:
        eid = uuid.UUID(doc_id)
    except ValueError:
        return []
    stmt = (
        select(Event, EventText, Calendar)
        .join(EventText, col(EventText.event_id) == col(Event.id))
        .join(Calendar, col(Calendar.id) == col(Event.calendar_id))
        .where(
            col(Event.id) == eid,
            col(Event.tenant_id) == tenant_id,
            col(Event.is_deleted).is_(False),
            col(Calendar.is_deleted).is_(False),
        )
        .order_by(col(EventText.locale).asc())
    )
    with tenant_scope(tenant_id):
        rows = (await db.execute(stmt)).all()
    return [event_text_to_document(event, text, calendar) for event, text, calendar in rows]


def _to_resource_principal(principal: Any) -> ResourcePrincipal:
    if isinstance(principal, ResourcePrincipal):
        return principal
    uid = getattr(principal, "user_id", None) or getattr(principal, "id", None)
    user_id = str(uid).strip() if uid is not None and str(uid).strip() else None
    raw_perms = getattr(principal, "permissions", None) or ()
    return ResourcePrincipal(user_id=user_id, permissions=frozenset(str(p) for p in raw_perms))


def event_sql_visibility_filter(principal: Any, doc_model: Any) -> Any:
    """Enforce ``sm_events.core.access.POLICY`` (``CalendarPolicy``) in SQL."""
    who = _to_resource_principal(principal)
    normalized_eid = func.replace(cast(col(Event.id), String), "-", "")
    stmt = (
        select(normalized_eid)
        .join(Calendar, col(Calendar.id) == col(Event.calendar_id))
        .where(col(Event.is_deleted).is_(False), col(Calendar.is_deleted).is_(False))
    )
    visible_ids = POLICY.filter(who, ACTION_VIEW, stmt)
    return func.replace(col(doc_model.doc_id), "-", "").in_(visible_ids)


def build_search_source() -> SearchSource:
    """Build the Events :class:`SearchSource` descriptor."""
    from sm_search.contracts import SearchSource

    perms = (constants.PERM_VIEW, constants.PERM_MANAGE)
    return SearchSource(
        id=SOURCE_ID,
        label=SOURCE_LABEL,
        label_key=SOURCE_LABEL_KEY,
        searchable_fields=("title", "summary", "body"),
        filterable_fields=("status", "locale", "calendar", "attendance_mode"),
        sortable_fields=("relevance", "sort_date", "title"),
        read_permissions=perms,
        draft_permissions=perms,
        iter_documents=iter_event_documents,
        get_document=get_event_documents,
        sql_visibility_filter=event_sql_visibility_filter,
    )


def register_search_source_if_installed(app: FastAPI) -> None:
    """Register the Events search source when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import register_search_source
    except ImportError:
        return
    register_search_source(app, build_search_source(), replace=True)


async def _enqueue_from_event(
    app: FastAPI, tenant_id: str, event_id: uuid.UUID, *, delete: bool
) -> None:
    try:
        from sm_search.contracts import enqueue_delete, enqueue_upsert
    except ImportError:
        return
    db_holder = getattr(getattr(app.state, "sm", None), "db", None)
    factory = getattr(db_holder, "session_factory", None)
    if factory is None:
        return
    try:
        async with factory() as db:
            if delete:
                await enqueue_delete(db, tenant_id, SOURCE_ID, str(event_id))
            else:
                await enqueue_upsert(db, tenant_id, SOURCE_ID, str(event_id))
            await db.commit()
    except Exception as exc:
        logger.warning("events.search: failed to enqueue %s (%s)", event_id, exc)


def register_search_event_handlers(bus: EventBus, app: FastAPI | None) -> None:
    """Subscribe to ``sm_events.contracts.events.*`` to keep the search outbox in sync."""
    if app is None:
        return

    async def _on_upsert(event: Any) -> None:
        await _enqueue_from_event(app, event.tenant_id, event.event_id, delete=False)

    async def _on_delete(event: EventDeleted) -> None:
        await _enqueue_from_event(app, event.tenant_id, event.event_id, delete=True)

    for ev_cls in (
        EventPublished,
        EventUpdated,
        EventRescheduled,
        EventCancelled,
        EventReinstated,
        EventRestored,
        EventUnpublished,
        OccurrenceSkipped,
    ):
        bus.subscribe(ev_cls, _on_upsert)
    bus.subscribe(EventDeleted, _on_delete)
