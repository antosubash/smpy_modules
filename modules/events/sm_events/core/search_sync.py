"""Outbox sync helpers and domain-event subscribers for Events' search source."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import FastAPI
from simple_module_core.eventing.events import EventBus
from sqlalchemy.ext.asyncio import AsyncSession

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
from sm_events.models import Event

logger = logging.getLogger(__name__)
SOURCE_ID = "events"


async def enqueue_event_upsert(db: AsyncSession, event: Event) -> None:
    """Queue a search outbox upsert (or delete if deleted) inside the caller's transaction."""
    if not event.tenant_id:
        return
    try:
        from sm_search.contracts import enqueue_delete, enqueue_upsert
    except ImportError:
        return
    if event.is_deleted:
        await enqueue_delete(db, event.tenant_id, SOURCE_ID, str(event.id))
    else:
        await enqueue_upsert(db, event.tenant_id, SOURCE_ID, str(event.id))


async def enqueue_event_delete(
    db: AsyncSession, tenant_id: str | None, event_id: uuid.UUID
) -> None:
    """Queue a search outbox delete inside the caller's transaction."""
    if not tenant_id:
        return
    try:
        from sm_search.contracts import enqueue_delete
    except ImportError:
        return
    await enqueue_delete(db, tenant_id, SOURCE_ID, str(event_id))


async def enqueue_calendar_events_reindex(db: AsyncSession, tenant_id: str | None) -> None:
    """Queue a reindex of events when a calendar's visibility, slug, or trash state changes."""
    if not tenant_id:
        return
    try:
        from sm_search.contracts import enqueue_reindex_source
    except ImportError:
        return
    await enqueue_reindex_source(db, tenant_id, SOURCE_ID)


async def _enqueue_from_event(
    app: FastAPI | None, tenant_id: str, event_id: uuid.UUID, *, delete: bool
) -> None:
    try:
        from sm_search.contracts import enqueue_delete, enqueue_upsert, resolve_session_factory
    except ImportError:
        return
    factory = resolve_session_factory(app)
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
    """Subscribe to ``sm_events.contracts.events.*`` (both web and worker processes)."""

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
