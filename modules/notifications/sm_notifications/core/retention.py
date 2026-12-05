"""The daily prune: notifications older than ``retention_days`` go, with their delivery rows.

:func:`prune` handles the bound tenant in batches of :data:`PRUNE_BATCH`, each committed on
its own, so a large backlog never holds one long transaction. The delivery rows are deleted
first, in the same batch, so nothing relies on the database enforcing the cascade (SQLite
does only with its foreign-key pragma on). Preferences and email settings are not history and
are never pruned. :func:`prune_due` runs it in every tenant with expired rows, reading
``retention_days`` from the runtime's settings: without a runtime nothing is deleted.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import all_tenants as unscoped
from simple_module_db import no_tenant
from sqlalchemy import delete, select
from sqlmodel import col

from sm_notifications.core import constants, tenancy
from sm_notifications.models import Delivery, Notification

__all__ = ["prune", "prune_due"]

logger = logging.getLogger(__name__)

PRUNE_BATCH = constants.PRUNE_BATCH
"""Rows per batch (a module attribute, so tests can shrink it)."""

RuntimeFor = Callable[[Any], Awaitable[Any]]


async def prune(db: Any, now: datetime, retention_days: int) -> int:
    """Delete the bound tenant's notifications created before ``now - retention_days``, and
    their deliveries; commits each batch and returns the notifications deleted."""
    cutoff = now - timedelta(days=retention_days)
    removed = 0
    while True:
        ids = list(
            (
                await db.execute(
                    select(col(Notification.id))
                    .where(col(Notification.created_at) < cutoff)
                    .order_by(col(Notification.created_at))
                    .limit(PRUNE_BATCH)
                )
            ).scalars()
        )
        if not ids:
            break
        await db.execute(
            delete(Delivery)
            .where(col(Delivery.notification_id).in_(ids))
            .execution_options(synchronize_session=False)
        )
        await db.execute(
            delete(Notification)
            .where(col(Notification.id).in_(ids))
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        removed += len(ids)
        if len(ids) < PRUNE_BATCH:
            break
    return removed


async def _expired_tenants(factory: Any, before: datetime) -> list[str]:
    """Every tenant with a notification older than ``before`` (the shortest retention)."""
    with unscoped():
        async with factory() as db:
            stmt = tenancy.all_tenants(
                select(col(Notification.tenant_id))
                .where(col(Notification.created_at) < before)
                .distinct()
            )
            return sorted((await db.execute(stmt)).scalars())


async def prune_due(factory: Any, *, runtime_for: RuntimeFor, now: datetime | None = None) -> int:
    """Run :func:`prune` in every tenant that has something old enough; the rows deleted."""
    now = now or utcnow()
    removed = 0
    # A day is the least retention_days allows: every tenant past it is a candidate.
    with no_tenant():
        for tenant in await _expired_tenants(factory, now - timedelta(days=1)):
            if not tenancy.valid_tenant(tenant):
                logger.warning("notifications: prune skips rows with invalid tenant %r", tenant)
                continue
            with tenancy.tenant_scope(tenant):
                async with factory() as db:
                    runtime = await runtime_for(db)
                    if runtime is None:
                        return removed
                    try:
                        removed += await prune(db, now, runtime.settings.retention_days)
                    except Exception as exc:
                        logger.warning(
                            "notifications: prune failed for tenant %r (%s)",
                            tenant,
                            type(exc).__name__,
                        )
    return removed
