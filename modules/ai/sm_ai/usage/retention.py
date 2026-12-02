"""Retention cleanup for expired AI usage events."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from simple_module_db import no_tenant
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_ai.core.constants import DEFAULT_USAGE_RETENTION_DAYS
from sm_ai.core.tenancy import all_tenants, bound_tenant, tenant_scope
from sm_ai.models.thread import utcnow
from sm_ai.models.usage import AiUsageEvent


def _configured_retention_days() -> int:
    from sm_ai.core import services

    try:
        settings = services.current_settings()
    except Exception:
        return DEFAULT_USAGE_RETENTION_DAYS
    raw = getattr(settings, "usage_retention_days", DEFAULT_USAGE_RETENTION_DAYS)
    return int(raw) if isinstance(raw, int) else DEFAULT_USAGE_RETENTION_DAYS


async def purge_expired_usage(
    session: AsyncSession,
    *,
    older_than_days: int | None = None,
    now: datetime | None = None,
) -> int:
    """Hard-delete usage events in the bound tenant older than ``older_than_days``.

    When ``older_than_days`` is ``None``, reads ``AiSettings.usage_retention_days``
    (defaulting to 90). A value ``<= 0`` disables retention and returns ``0``.
    """
    days = _configured_retention_days() if older_than_days is None else older_than_days
    if days <= 0:
        return 0
    tenant_id = bound_tenant()
    cutoff = (now or utcnow()) - timedelta(days=days)
    stmt = (
        delete(AiUsageEvent)
        .where(
            col(AiUsageEvent.tenant_id) == tenant_id,
            col(AiUsageEvent.created_at) < cutoff,
        )
        .returning(col(AiUsageEvent.id))
    )
    deleted_ids = list((await session.execute(stmt)).scalars().all())
    if deleted_ids:
        await session.flush()
    return len(deleted_ids)


async def purge_expired_usage_all_tenants(
    session_factory: Any,
    *,
    older_than_days: int | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Enumerate tenants with usage events and purge expired rows per tenant."""
    days = _configured_retention_days() if older_than_days is None else older_than_days
    if days <= 0:
        return {"tenants": 0, "deleted": 0}

    with no_tenant():
        async with session_factory() as session:
            stmt = all_tenants(select(col(AiUsageEvent.tenant_id)).distinct()).execution_options(
                all_tenants=True
            )
            tenants = list((await session.execute(stmt)).scalars().all())

    deleted = 0
    for tenant_id in tenants:
        with tenant_scope(tenant_id):
            async with session_factory() as session:
                deleted += await purge_expired_usage(
                    session,
                    older_than_days=days,
                    now=now,
                )
                await session.commit()
    return {"tenants": len(tenants), "deleted": deleted}
