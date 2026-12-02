"""Retention cleanup for expired idle AI threads."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from simple_module_db import no_tenant
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_ai.core.constants import DEFAULT_THREAD_RETENTION_DAYS
from sm_ai.core.tenancy import all_tenants, bound_tenant, tenant_scope
from sm_ai.models.thread import AiMessage, AiThread, utcnow
from sm_ai.threads.protocol import THREAD_STATUS_IDLE

DEFAULT_RETENTION_DAYS = DEFAULT_THREAD_RETENTION_DAYS


def _configured_retention_days() -> int:
    from sm_ai.core import services

    try:
        settings = services.current_settings()
    except Exception:
        return DEFAULT_RETENTION_DAYS
    raw = getattr(settings, "thread_retention_days", DEFAULT_RETENTION_DAYS)
    return int(raw) if isinstance(raw, int) else DEFAULT_RETENTION_DAYS


async def purge_expired_threads(
    session: AsyncSession,
    *,
    older_than_days: int | None = None,
    now: datetime | None = None,
) -> int:
    """Hard-delete idle threads in the bound tenant older than ``older_than_days``.

    When ``older_than_days`` is ``None``, reads ``AiSettings.thread_retention_days``
    (defaulting to 90). A value ``<= 0`` disables retention and returns ``0``.
    Running or awaiting-approval threads are never purged.

    Deletes atomically via a guarded ``DELETE ... WHERE status = 'idle' AND
    updated_at < cutoff RETURNING id`` so a thread claimed concurrently cannot
    be deleted, then removes any remaining messages for the actually-deleted IDs
    (covering SQLite connections where ``PRAGMA foreign_keys`` is off).
    """
    days = _configured_retention_days() if older_than_days is None else older_than_days
    if days <= 0:
        return 0
    tenant_id = bound_tenant()
    cutoff = (now or utcnow()) - timedelta(days=days)
    delete_stmt = (
        delete(AiThread)
        .where(
            col(AiThread.tenant_id) == tenant_id,
            col(AiThread.status) == THREAD_STATUS_IDLE,
            col(AiThread.updated_at) < cutoff,
        )
        .returning(col(AiThread.id))
    )
    deleted_ids = list((await session.execute(delete_stmt)).scalars().all())
    if not deleted_ids:
        return 0

    await session.execute(
        delete(AiMessage).where(
            col(AiMessage.tenant_id) == tenant_id,
            col(AiMessage.thread_id).in_(deleted_ids),
        )
    )
    await session.flush()
    return len(deleted_ids)


async def purge_expired_threads_all_tenants(
    session_factory: Any,
    *,
    older_than_days: int | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Enumerate tenants with threads and purge expired idle threads per tenant."""
    days = _configured_retention_days() if older_than_days is None else older_than_days
    if days <= 0:
        return {"tenants": 0, "deleted": 0}

    with no_tenant():
        async with session_factory() as session:
            stmt = all_tenants(select(col(AiThread.tenant_id)).distinct()).execution_options(
                all_tenants=True
            )
            tenants = list((await session.execute(stmt)).scalars().all())

    deleted = 0
    for tenant_id in tenants:
        with tenant_scope(tenant_id):
            async with session_factory() as session:
                deleted += await purge_expired_threads(
                    session,
                    older_than_days=days,
                    now=now,
                )
                await session.commit()
    return {"tenants": len(tenants), "deleted": deleted}
