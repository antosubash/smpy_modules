"""The daily prune: notifications older than ``retention_days`` go, with their delivery rows.

:func:`prune` handles the bound tenant in batches of :data:`PRUNE_BATCH`, each committed on
its own, so a large backlog never holds one long transaction. The delivery rows are deleted
first, in the same batch, so nothing relies on the database enforcing the cascade (SQLite
does only with its foreign-key pragma on). Preferences and email settings are not history and
are never pruned. :func:`prune_due` runs it in every tenant with expired rows, reading
``retention_days`` from the runtime's settings: without a runtime nothing is deleted.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import delete, select
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.core.sweep import sweep_tenants
from sm_notifications.delivery.runtime import RuntimeFor
from sm_notifications.models import Delivery, Notification

__all__ = ["prune", "prune_due"]

PRUNE_BATCH = constants.PRUNE_BATCH
"""Rows per batch (a module attribute, so tests can shrink it)."""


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


async def prune_due(factory: Any, *, runtime_for: RuntimeFor, now: datetime | None = None) -> int:
    """Run :func:`prune` in every tenant that has something old enough; the rows deleted."""
    at = now or utcnow()
    # A day is the least retention_days allows: every tenant past it is a candidate.
    expired = col(Notification.created_at) < at - timedelta(days=1)
    return await sweep_tenants(
        factory,
        column=col(Notification.tenant_id),
        where=(expired,),
        runtime_for=runtime_for,
        label="prune",
        run_tenant=lambda runtime, db: prune(db, at, runtime.settings.retention_days),
    )
