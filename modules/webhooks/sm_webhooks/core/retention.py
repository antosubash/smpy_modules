"""Daily retention sweep pruning old ``webhooks_delivery`` rows per tenant."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session, mark_written
from sqlalchemy import delete, distinct, select
from sqlmodel import col

from sm_webhooks.core import constants
from sm_webhooks.core.settings import WebhooksSettings, settings_for_worker
from sm_webhooks.core.tenancy import all_tenants, tenant_scope, valid_tenant
from sm_webhooks.models import WebhookDelivery

logger = logging.getLogger(__name__)


_TERMINAL_STATUSES = (constants.STATUS_DELIVERED, constants.STATUS_DEAD)


async def _tenants_with_expired(factory: Callable[[], Any], cutoff: datetime) -> list[str]:
    async with factory() as session:
        stmt = all_tenants(
            select(distinct(col(WebhookDelivery.tenant_id)))
            .where(col(WebhookDelivery.status).in_(_TERMINAL_STATUSES))
            .where(col(WebhookDelivery.created_at) < cutoff)
        )
        rows = (await session.execute(stmt)).scalars().all()
    return [t for t in rows if valid_tenant(t)]


async def prune_tenant(
    factory: Callable[[], Any],
    tenant_id: str,
    *,
    cutoff: datetime,
    batch_size: int = constants.PRUNE_BATCH,
) -> int:
    """Delete terminal deliveries older than ``cutoff`` for one tenant in bounded batches."""
    total = 0
    with tenant_scope(tenant_id):
        while True:
            async with factory() as session:
                ids_stmt = (
                    select(col(WebhookDelivery.id))
                    .where(col(WebhookDelivery.status).in_(_TERMINAL_STATUSES))
                    .where(col(WebhookDelivery.created_at) < cutoff)
                    .limit(batch_size)
                )
                ids = (await session.execute(ids_stmt)).scalars().all()
                if not ids:
                    break
                del_stmt = (
                    delete(WebhookDelivery)
                    .where(col(WebhookDelivery.id).in_(ids))
                    .where(col(WebhookDelivery.status).in_(_TERMINAL_STATUSES))
                    .where(col(WebhookDelivery.created_at) < cutoff)
                )
                result = await session.execute(del_stmt)
                removed = int(result.rowcount or 0)
                mark_written(session)
                await finalize_session(session)
                total += removed
                if len(ids) < batch_size:
                    break
    return total


async def prune_due(
    factory: Callable[[], Any],
    *,
    settings: WebhooksSettings | None = None,
    now: datetime | None = None,
    batch_size: int = constants.PRUNE_BATCH,
) -> int:
    """Prune expired webhook deliveries across every tenant."""
    cfg = settings or settings_for_worker()
    reference = now or utcnow()
    cutoff = reference - timedelta(days=cfg.retention_days)
    tenants = await _tenants_with_expired(factory, cutoff)
    total = 0
    for tenant_id in tenants:
        try:
            total += await prune_tenant(factory, tenant_id, cutoff=cutoff, batch_size=batch_size)
        except Exception as exc:
            logger.warning("webhooks: retention prune failed (%s)", type(exc).__name__)
    return total
