"""Transaction-safe outbox enqueue helpers for sibling modules."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from sm_search.core.constants import (
    OUTBOX_ACTION_DELETE,
    OUTBOX_ACTION_REINDEX,
    OUTBOX_ACTION_UPSERT,
)
from sm_search.core.tenancy import tenant_scope
from sm_search.models.outbox import SearchOutboxRow


async def _enqueue(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
    doc_id: str,
    action: str,
) -> SearchOutboxRow | None:
    row = SearchOutboxRow(
        tenant_id=tenant_id,
        source_id=source_id,
        doc_id=doc_id,
        action=action,
    )
    try:
        async with db.begin_nested():
            with tenant_scope(tenant_id):
                db.add(row)
                await db.flush()
    except (OperationalError, ProgrammingError) as exc:
        msg = str(exc).lower()
        if "search_outbox" in msg and ("no such table" in msg or "does not exist" in msg):
            return None
        raise
    return row


async def enqueue_upsert(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
    doc_id: str,
) -> SearchOutboxRow | None:
    """Queue an upsert for ``(tenant_id, source_id, doc_id)`` in the caller's transaction."""
    return await _enqueue(db, tenant_id, source_id, doc_id, OUTBOX_ACTION_UPSERT)


async def enqueue_delete(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
    doc_id: str,
) -> SearchOutboxRow | None:
    """Queue a delete for ``(tenant_id, source_id, doc_id)`` in the caller's transaction."""
    return await _enqueue(db, tenant_id, source_id, doc_id, OUTBOX_ACTION_DELETE)


async def enqueue_reindex_source(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
) -> SearchOutboxRow | None:
    """Queue a full reindex of ``source_id`` for ``tenant_id`` in the caller's transaction."""
    return await _enqueue(db, tenant_id, source_id, "", OUTBOX_ACTION_REINDEX)


def resolve_session_factory(app: Any = None) -> Any:
    """Return ``app.state.sm.db.session_factory`` when ``app`` is given, else the worker factory."""
    if app is not None:
        db_holder = getattr(getattr(app.state, "sm", None), "db", None)
        factory = getattr(db_holder, "session_factory", None)
        if factory is not None:
            return factory
    try:
        from sm_search.core.worker import worker_session_factory

        return worker_session_factory()
    except Exception:
        return None
