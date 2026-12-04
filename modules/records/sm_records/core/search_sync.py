"""Outbox sync helpers and domain-event subscribers for Records' search source."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from simple_module_core.eventing.events import EventBus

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

logger = logging.getLogger(__name__)
SOURCE_ID = "records"


async def _enqueue(app: FastAPI | None, tenant_id: str, doc_id: str, action: str) -> None:
    try:
        from sm_search.contracts import (
            enqueue_delete,
            enqueue_reindex_source,
            enqueue_upsert,
            resolve_session_factory,
        )
    except ImportError:
        return
    factory = resolve_session_factory(app)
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
    """Subscribe to ``sm_records.contracts.events.*`` (both web and worker processes)."""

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
