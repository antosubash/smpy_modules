"""One delivery pass over every tenant with due email rows.

The only cross-tenant read is the list of tenants with due rows; each tenant is
then claimed, committed and sent under its own ``tenant_scope``, one at a time,
inside one install-wide budget (``DELIVERY_BATCH`` rows per tick). ``now`` only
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


async def deliver_due(
    factory: Any,
    *,
    runtime_for: RuntimeFor,
    now: datetime | None = None,
    budget: int = constants.DELIVERY_BATCH,
) -> DeliveryStats:
    """Send the due email rows of every tenant; ``runtime_for(db)`` supplies the host."""
    now = now or send._wall()
    total = DeliveryStats()
    with no_tenant():
        for tenant in await tenants_where(factory, col(Delivery.tenant_id), *due(now)):
            if budget <= 0:
                break
            if not tenancy.valid_tenant(tenant):
                logger.warning("notifications: delivery skips rows with invalid tenant %r", tenant)
                continue
            with tenancy.tenant_scope(tenant):
                async with factory() as db:
                    runtime = await runtime_for(db)
                    if runtime is None:
                        return total
                    # Each tenant's lease starts at its own claim, and its send deadline
                    # is measured from the same moment: a tenant reached minutes into
                    # the tick never sends past its lease.
                    started, claimed_at = send._clock(), send._wall()
                    rows = await claim_batch(db, claimed_at, limit=budget)
                    await db.commit()
                    budget -= len(rows)
                    claimed = [(r.id, r.attempts, r.next_attempt_at) for r in rows]
                    try:
                        total += await deliver_batch(
                            runtime, db, rows, now=claimed_at, started=started
                        )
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
                        total += stats
    return total
