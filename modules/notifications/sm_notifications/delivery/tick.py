"""One delivery pass over every tenant with due email rows.

The only cross-tenant read is the list of tenants with due rows; each tenant is
then claimed, committed and sent under its own ``tenant_scope``, one at a time,
inside one install-wide row budget (``DELIVERY_BATCH``) and time budget
(``BATCH_SECONDS``). Budgets are split fairly across active tenants in
round-robin passes so one tenant's backlog cannot starve others, while unused
rows and time are redistributed to tenants that still have work. ``now`` only
picks the due tenants: each claim is stamped with the time it is made. Without a
runtime (the headless app failed to build) nothing is claimed, so no attempt
is spent: the rows wait for the next tick.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from simple_module_db import no_tenant
from sqlmodel import col

from sm_notifications.core import constants, tenancy
from sm_notifications.core.sweep import tenants_where
from sm_notifications.delivery import send
from sm_notifications.delivery.claim import claim_batch, due
from sm_notifications.delivery.runtime import RuntimeFor
from sm_notifications.delivery.send import DeliveryStats, deliver_batch, release_claimed
from sm_notifications.models import Delivery

__all__ = ["deliver_due"]

logger = logging.getLogger(__name__)


async def _deliver_tenant(
    factory: Any,
    tenant: str,
    runtime_for: RuntimeFor,
    row_limit: int,
    time_limit: float,
) -> tuple[DeliveryStats | None, int, float, bool]:
    """Claim and deliver one tenant's slice.

    Returns ``(stats, claimed_count, elapsed_seconds, failed)``. ``stats`` is
    ``None`` when ``runtime_for`` returned ``None`` (abort the sweep).
    """
    with tenancy.tenant_scope(tenant):
        async with factory() as db:
            runtime = await runtime_for(db)
            if runtime is None:
                return None, 0, 0.0, False
            # Each tenant's lease starts at its own claim, and its send deadline
            # is measured from the same moment: a tenant reached minutes into
            # the tick never sends past its lease.
            started, claimed_at = send._clock(), send._wall()
            rows = await claim_batch(db, claimed_at, limit=row_limit)
            await db.commit()
            claimed = [(r.id, r.attempts, r.next_attempt_at) for r in rows]
            try:
                stats = await deliver_batch(
                    runtime,
                    db,
                    rows,
                    now=claimed_at,
                    started=started,
                    time_budget=time_limit,
                )
                return stats, len(rows), max(0.0, send._clock() - started), False
            except Exception as exc:
                # The class only: a message or traceback can quote an address.
                logger.warning(
                    "notifications: delivery failed for tenant %r (%s)",
                    tenant,
                    type(exc).__name__,
                )
                # Not a send's failure: the rows the pass never reached go back
                # unsent, their attempts refunded, rather than aging into failed.
                stats = DeliveryStats()
                await release_claimed(db, claimed, stats)
                return stats, len(rows), max(0.0, send._clock() - started), True


async def deliver_due(
    factory: Any,
    *,
    runtime_for: RuntimeFor,
    now: datetime | None = None,
    budget: int = constants.DELIVERY_BATCH,
    time_budget: float = constants.BATCH_SECONDS,
) -> DeliveryStats:
    """Send the due email rows of every tenant; ``runtime_for(db)`` supplies the host."""
    now = now or send._wall()
    total = DeliveryStats()
    if budget <= 0 or time_budget <= 0:
        return total
    with no_tenant():
        active: list[str] = []
        for tenant in await tenants_where(factory, col(Delivery.tenant_id), *due(now)):
            if tenancy.valid_tenant(tenant):
                active.append(tenant)
            else:
                logger.warning("notifications: delivery skips rows with invalid tenant %r", tenant)
        remaining_rows = budget
        remaining_time = float(time_budget)
        while active and remaining_rows > 0 and remaining_time > 0:
            next_round: list[str] = []
            for idx, tenant in enumerate(active):
                if remaining_rows <= 0 or remaining_time <= 0:
                    break
                left = len(active) - idx
                row_share = (remaining_rows + left - 1) // left
                time_share = remaining_time / left
                stats, claimed_count, elapsed, failed = await _deliver_tenant(
                    factory, tenant, runtime_for, row_share, time_share
                )
                if stats is None:
                    return total
                total += stats
                consumed = claimed_count - stats.released
                remaining_rows -= consumed
                remaining_time -= elapsed
                if not failed and (
                    (claimed_count == row_share and consumed > 0)
                    or (stats.released > 0 and elapsed > 0)
                ):
                    next_round.append(tenant)
            active = next_round
    return total
