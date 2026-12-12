"""One delivery pass over every tenant with due email rows.

The only cross-tenant read is the list of tenants with due rows; each tenant is
then claimed, committed and sent under its own ``tenant_scope``, one at a time,
inside one install-wide row budget (``DELIVERY_BATCH``) and send-start time
budget (``BATCH_SECONDS``, measured from sweep entry). Budgets are split fairly
across active tenants in round-robin passes so one tenant's backlog cannot
starve others, while unused rows and time are redistributed to tenants that
made progress and still have work. Each sweep rotates the starting tenant by
the tick index (``now`` / ``DELIVER_INTERVAL_SECONDS``) so even when more
tenants are active than fit in one sweep, every tenant reaches the front across
consecutive ticks. ``now`` only picks the due tenants and rotation offset: each
claim is stamped with the time it is made. Without a runtime (the headless app
failed to build) nothing is claimed, so no attempt is spent: the rows wait for
the next tick.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from simple_module_db import no_tenant
from sqlmodel import col

from sm_notifications.core import constants, tenancy
from sm_notifications.core.settings import tenant_immediate_per_hour
from sm_notifications.core.sweep import resolve_tick_runtime, valid_tenants_where
from sm_notifications.delivery import send
from sm_notifications.delivery.claim import claim_batch, due, release_claimed
from sm_notifications.delivery.runtime import DeliveryRuntime, RuntimeFor
from sm_notifications.delivery.send import DeliveryStats, deliver_batch
from sm_notifications.models import Delivery

__all__ = ["deliver_due"]

logger = logging.getLogger(__name__)


async def _deliver_tenant(
    factory: Any,
    tenant: str,
    runtime: DeliveryRuntime,
    row_limit: int,
    tenants_left: int,
    sweep_deadline: float,
    caps: dict[str, int],
) -> tuple[DeliveryStats, int, bool]:
    """Claim and deliver one tenant's slice; returns ``(stats, claimed_count, failed)``."""
    with tenancy.tenant_scope(tenant):
        async with factory() as db:
            if sweep_deadline - send._clock() <= 0:
                return DeliveryStats(), 0, False
            if (
                runtime.settings.email_enabled or runtime.settings.push_enabled
            ) and tenant not in caps:
                try:
                    caps[tenant] = await tenant_immediate_per_hour(
                        db, tenant, runtime.settings.immediate_per_hour
                    )
                except Exception as exc:
                    logger.warning(
                        "notifications: delivery failed for tenant %r (%s)",
                        tenant,
                        type(exc).__name__,
                    )
                    await db.rollback()
                    return DeliveryStats(), 0, True
            # Each tenant's lease starts at its own claim, and its send deadline
            # is measured from the same moment: a tenant reached minutes into
            # the tick never sends past its lease.
            started = send._clock()
            remaining = sweep_deadline - started
            if remaining <= 0:
                return DeliveryStats(), 0, False
            claimed_at = send._wall()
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
                    time_budget=remaining / tenants_left,
                    sweep_budget=remaining,
                    immediate_per_hour=caps.get(tenant),
                )
                return stats, len(rows), False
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
                stats.released += await release_claimed(db, claimed, at=send._wall())
                return stats, len(rows), True


async def deliver_due(
    factory: Any,
    *,
    runtime_for: RuntimeFor,
    now: datetime | None = None,
    budget: int = constants.DELIVERY_BATCH,
    time_budget: float = constants.BATCH_SECONDS,
) -> DeliveryStats:
    """Send the due email rows of every tenant; ``runtime_for(db)`` supplies the host."""
    sweep_deadline = send._clock() + float(time_budget)
    now = now or send._wall()
    total = DeliveryStats()
    if budget <= 0 or time_budget <= 0:
        return total
    with no_tenant():
        active = await valid_tenants_where(
            factory, col(Delivery.tenant_id), *due(now), label="delivery"
        )
        if not active:
            return total
        runtime = await resolve_tick_runtime(factory, runtime_for)
        if runtime is None:
            return total
        if len(active) > 1:
            offset = int(now.timestamp() // constants.DELIVER_INTERVAL_SECONDS) % len(active)
            active = active[offset:] + active[:offset]
        remaining_rows = budget
        caps: dict[str, int] = {}
        while active and remaining_rows > 0 and sweep_deadline - send._clock() > 0:
            next_round: list[str] = []
            for idx, tenant in enumerate(active):
                remaining_time = sweep_deadline - send._clock()
                if remaining_rows <= 0 or remaining_time <= 0:
                    break
                left = len(active) - idx
                row_share = (remaining_rows + left - 1) // left
                stats, claimed_count, failed = await _deliver_tenant(
                    factory, tenant, runtime, row_share, left, sweep_deadline, caps
                )
                total += stats
                consumed = claimed_count - stats.released
                remaining_rows -= consumed
                if (
                    not failed
                    and consumed > 0
                    and (claimed_count == row_share or stats.released > 0)
                ):
                    next_round.append(tenant)
            active = next_round
    return total
