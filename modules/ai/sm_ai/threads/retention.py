"""Retention cleanup for expired idle AI threads."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import delete
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_ai.core import services
from sm_ai.core.tenancy import all_tenants, bound_tenant, tenant_scope
from sm_ai.models.thread import AiMessage, AiThread, utcnow
from sm_ai.threads.protocol import THREAD_STATUS_IDLE

DEFAULT_RETENTION_DAYS = 90


def _configured_retention_days() -> int:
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
    """
    days = _configured_retention_days() if older_than_days is None else older_than_days
    if days <= 0:
        return 0
    tenant_id = bound_tenant()
    cutoff = (now or utcnow()) - timedelta(days=days)
    id_stmt = select(col(AiThread.id)).where(
        col(AiThread.tenant_id) == tenant_id,
        col(AiThread.status) == THREAD_STATUS_IDLE,
        col(AiThread.updated_at) < cutoff,
    )
    expired_ids = list((await session.execute(id_stmt)).scalars().all())
    if not expired_ids:
        return 0

    await session.execute(
        delete(AiMessage).where(
            col(AiMessage.tenant_id) == tenant_id,
            col(AiMessage.thread_id).in_(expired_ids),
        )
    )
    result = cast(
        CursorResult[Any],
        await session.execute(
            delete(AiThread).where(
                col(AiThread.tenant_id) == tenant_id,
                col(AiThread.id).in_(expired_ids),
            )
        ),
    )
    await session.flush()
    return int(result.rowcount or 0)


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

    async with session_factory() as session:
        stmt = all_tenants(select(col(AiThread.tenant_id)).distinct())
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
