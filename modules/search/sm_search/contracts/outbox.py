"""Transaction-safe outbox enqueue helpers for sibling modules."""

from __future__ import annotations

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
) -> SearchOutboxRow:
    row = SearchOutboxRow(
        tenant_id=tenant_id,
        source_id=source_id,
        doc_id=doc_id,
        action=action,
    )
    with tenant_scope(tenant_id):
        db.add(row)
        await db.flush()
    return row


async def enqueue_upsert(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
    doc_id: str,
) -> SearchOutboxRow:
    """Queue an upsert for ``(tenant_id, source_id, doc_id)`` in the caller's transaction."""
    return await _enqueue(db, tenant_id, source_id, doc_id, OUTBOX_ACTION_UPSERT)


async def enqueue_delete(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
    doc_id: str,
) -> SearchOutboxRow:
    """Queue a delete for ``(tenant_id, source_id, doc_id)`` in the caller's transaction."""
    return await _enqueue(db, tenant_id, source_id, doc_id, OUTBOX_ACTION_DELETE)


async def enqueue_reindex_source(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
) -> SearchOutboxRow:
    """Queue a full reindex of ``source_id`` for ``tenant_id`` in the caller's transaction."""
    return await _enqueue(db, tenant_id, source_id, "", OUTBOX_ACTION_REINDEX)
