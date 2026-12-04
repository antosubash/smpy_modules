"""Optional ``simple_module_search`` source for Events.

Soft-optional: imports from ``sm_search.contracts`` only inside helpers so
Events boots and serves normally when ``simple_module_search`` is absent.
"""

from __future__ import annotations

import html
import re
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from sqlalchemy import String, cast, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_events.core import constants
from sm_events.core import locales as event_locales
from sm_events.core.access import ACTION_WRITE_EVENTS, POLICY
from sm_events.core.search_sync import (
    SOURCE_ID,
    enqueue_calendar_events_reindex,
    enqueue_event_delete,
    enqueue_event_upsert,
    register_search_event_handlers,
)
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Calendar, Event, EventText, Visibility
from sm_events.models.enums import EventStatus
from sm_events.web.endpoints.public import _urls as public_urls

if TYPE_CHECKING:
    from sm_search.contracts import SearchDocument, SearchSource

__all__ = [
    "SOURCE_ID",
    "SOURCE_LABEL",
    "SOURCE_LABEL_KEY",
    "build_search_source",
    "enqueue_calendar_events_reindex",
    "enqueue_event_delete",
    "enqueue_event_upsert",
    "event_sql_visibility_filter",
    "event_text_to_document",
    "get_event_documents",
    "iter_event_documents",
    "register_search_event_handlers",
    "register_search_source_if_installed",
]

SOURCE_LABEL = "Events"
SOURCE_LABEL_KEY = "events.menu.events"
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", raw)
    return _WS_RE.sub(" ", html.unescape(text)).strip()


def _effective_public_prefix() -> str:
    configured = public_urls.prefix()
    if configured != constants.DEFAULT_PUBLIC_PREFIX:
        return configured
    try:
        from background_tasks import settings_for

        from sm_events.core import public_prefix
        from sm_events.core.settings import EventsSettings

        stored = settings_for(EventsSettings, constants.PACKAGE).public_prefix
        return public_prefix.effective(stored, taken=frozenset())
    except Exception:
        return configured


def event_text_to_document(
    event: Event, text: EventText, calendar: Calendar, *, prefix: str | None = None
) -> SearchDocument:
    """Convert one ``(Event, EventText, Calendar)`` tuple into a zero-PII ``SearchDocument``."""
    from sm_search.contracts import SearchDocument

    is_published = (
        event.status == EventStatus.PUBLISHED.value
        and not event.is_deleted
        and not calendar.is_deleted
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
    effective_prefix = prefix if prefix is not None else _effective_public_prefix()
    public_url = (
        public_urls.build_event_path(
            text.slug, base=f"{event_locales.path_prefix(text.locale)}{effective_prefix}"
        )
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
    """Enforce ``visible_events()`` semantics in SQL: published on visible calendars, or
    unpublished ONLY on calendars where the caller holds ``ACTION_WRITE_EVENTS``."""
    who = _to_resource_principal(principal)
    normalized_eid = func.replace(cast(col(Event.id), String), "-", "")
    in_visible_cal = col(Event.calendar_id).in_(
        POLICY.filter(
            who, ACTION_VIEW, select(col(Calendar.id)).where(col(Calendar.is_deleted).is_(False))
        )
    )
    writable_cal = col(Event.calendar_id).in_(
        POLICY.filter(
            who,
            ACTION_WRITE_EVENTS,
            select(col(Calendar.id)).where(col(Calendar.is_deleted).is_(False)),
        )
    )
    visible_eids = select(normalized_eid).where(
        col(Event.is_deleted).is_(False),
        in_visible_cal,
        or_(col(Event.status) == EventStatus.PUBLISHED.value, writable_cal),
    )
    return func.replace(col(doc_model.doc_id), "-", "").in_(visible_eids)


def build_search_source() -> SearchSource:
    """Build the Events :class:`SearchSource` descriptor."""
    from sm_search.contracts import SearchSource

    return SearchSource(
        id=SOURCE_ID,
        label=SOURCE_LABEL,
        label_key=SOURCE_LABEL_KEY,
        searchable_fields=("title", "summary", "body"),
        filterable_fields=("status", "locale", "calendar", "attendance_mode"),
        sortable_fields=("relevance", "sort_date", "title"),
        read_permissions=(constants.PERM_VIEW, constants.PERM_MANAGE),
        draft_permissions=(constants.PERM_VIEW, constants.PERM_EDIT, constants.PERM_MANAGE),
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
