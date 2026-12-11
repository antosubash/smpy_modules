"""Outbox coalescing and draining for ``simple_module_search``."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from weakref import WeakValueDictionary

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.contracts.types import SearchSource
from sm_search.core import constants
from sm_search.core.settings import SearchSettings, current_settings
from sm_search.core.tenancy import all_tenants, tenant_scope
from sm_search.indexing.service import delete_document, reindex_source, upsert_documents
from sm_search.models.outbox import SearchOutboxRow

logger = logging.getLogger(__name__)


async def _delete_outbox_rows(
    db: AsyncSession,
    tid: str,
    items: list[SearchOutboxRow],
) -> None:
    ids = [r.id for r in items if r.id is not None]
    if ids:
        with tenant_scope(tid):
            await db.execute(
                delete(SearchOutboxRow).where(
                    col(SearchOutboxRow.tenant_id) == tid,
                    col(SearchOutboxRow.id).in_(ids),
                )
            )


async def _mark_failed(
    db: AsyncSession,
    tid: str,
    items: list[SearchOutboxRow],
    exc: Exception,
) -> None:
    msg = f"{type(exc).__name__}: {exc}"[:500]
    ids = [r.id for r in items if r.id is not None]
    if not ids:
        return
    with tenant_scope(tid):
        await db.execute(
            update(SearchOutboxRow)
            .where(
                col(SearchOutboxRow.tenant_id) == tid,
                col(SearchOutboxRow.id).in_(ids),
            )
            .values(
                attempts=col(SearchOutboxRow.attempts) + 1,
                last_error=msg,
            )
        )
        await db.flush()


async def drain_outbox(
    db: AsyncSession,
    sources: Mapping[str, SearchSource],
    *,
    tenant_id: str | None = None,
    batch_size: int = constants.OUTBOX_DRAIN_BATCH_SIZE,
    settings: SearchSettings | None = None,
) -> dict[str, int]:
    """Coalesce and apply pending ``search_outbox`` entries."""
    cfg = settings or current_settings()
    if cfg.indexing_paused:
        return {"paused": 1, "processed": 0, "failed": 0, "coalesced": 0}
    if not sources:
        return {"paused": 0, "processed": 0, "failed": 0, "coalesced": 0}

    stmt = (
        select(SearchOutboxRow)
        .where(
            col(SearchOutboxRow.attempts) < constants.OUTBOX_MAX_ATTEMPTS,
            col(SearchOutboxRow.source_id).in_(list(sources)),
        )
        .order_by(col(SearchOutboxRow.id).asc())
        .limit(batch_size)
    )
    if tenant_id is not None:
        stmt = stmt.where(col(SearchOutboxRow.tenant_id) == tenant_id)
        with tenant_scope(tenant_id):
            rows = list((await db.execute(stmt)).scalars())
    else:
        cross_stmt = all_tenants(stmt).execution_options(all_tenants=True)
        rows = list((await db.execute(cross_stmt)).scalars())

    if not rows:
        return {"paused": 0, "processed": 0, "failed": 0, "coalesced": 0}

    reindex_groups: dict[tuple[str, str], list[SearchOutboxRow]] = {}
    doc_groups: dict[tuple[str, str, str], list[SearchOutboxRow]] = {}
    for row in rows:
        if row.action == constants.OUTBOX_ACTION_REINDEX:
            reindex_groups.setdefault((row.tenant_id, row.source_id), []).append(row)
        else:
            doc_groups.setdefault((row.tenant_id, row.source_id, row.doc_id), []).append(row)

    for key in list(doc_groups):
        if (key[0], key[1]) in reindex_groups:
            reindex_groups[(key[0], key[1])].extend(doc_groups.pop(key))

    processed = 0
    failed = 0
    coalesced = len(rows) - (len(reindex_groups) + len(doc_groups))

    for (tid, sid), items in reindex_groups.items():
        source = sources.get(sid)
        if source is None:
            continue
        try:
            async with db.begin_nested():
                await reindex_source(db, tid, source, with_embeddings=cfg.semantic_enabled)
                await _delete_outbox_rows(db, tid, items)
            processed += 1
        except Exception as exc:
            logger.warning("search: outbox reindex failed for %s/%s: %s", tid, sid, exc)
            await _mark_failed(db, tid, items, exc)
            failed += 1

    for (tid, sid, did), items in doc_groups.items():
        latest = items[-1]
        source = sources.get(sid)
        if source is None:
            continue
        try:
            async with db.begin_nested():
                if latest.action == constants.OUTBOX_ACTION_DELETE:
                    await delete_document(db, tid, sid, did)
                else:
                    with tenant_scope(tid):
                        docs = await source.get_document(db, tid, did)
                    await delete_document(db, tid, sid, did)
                    if docs:
                        await upsert_documents(db, tid, docs, with_embeddings=cfg.semantic_enabled)
                await _delete_outbox_rows(db, tid, items)
            processed += 1
        except Exception as exc:
            logger.warning("search: outbox op failed for %s/%s/%s: %s", tid, sid, did, exc)
            await _mark_failed(db, tid, items, exc)
            failed += 1

    return {"paused": 0, "processed": processed, "failed": failed, "coalesced": coalesced}


def _is_celery_eager() -> bool:
    try:
        from celery import current_app

        return bool(current_app.conf.task_always_eager)
    except Exception:
        return False


# One lock per running event loop serializes inline eager drains (e.g. SQLite write contention).
# Weak values let idle locks be GC'd even after contention binds an asyncio.Lock to its loop.
_eager_drain_locks: WeakValueDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    WeakValueDictionary()
)


def _eager_drain_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _eager_drain_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _eager_drain_locks[loop] = lock
    return lock


async def drain_outbox_if_eager(
    db: AsyncSession,
    sources: Mapping[str, SearchSource],
    *,
    tenant_id: str,
    settings: SearchSettings | None = None,
) -> None:
    """Drain pending outbox entries inline when running in Celery eager mode (dev/E2E)."""
    cfg = settings or current_settings()
    if cfg.indexing_paused or not sources or not _is_celery_eager():
        return
    async with _eager_drain_lock():
        try:
            summary = await drain_outbox(db, sources, tenant_id=tenant_id, settings=cfg)
            if summary.get("processed", 0) > 0 or summary.get("failed", 0) > 0:
                await db.commit()
        except BaseException:
            await db.rollback()
            raise
