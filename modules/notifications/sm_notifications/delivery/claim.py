"""Claim due email rows before sending them.

A claim bumps ``attempts`` and pushes ``next_attempt_at`` ahead by the lease,
and the caller commits it *before* anything is sent. A worker killed between
the send and marking the row ``sent`` therefore sends it again at most once
more, after the lease, and a row whose leases keep running out stops at
:data:`~sm_notifications.core.constants.MAX_ATTEMPTS` as ``failed``.
On Postgres the rows are read ``FOR UPDATE SKIP LOCKED``, so two workers
never take the same row; SQLite has a single writer.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.models import Delivery

__all__ = ["claim_batch", "due"]

_LEASE = timedelta(minutes=constants.CLAIM_LEASE_MINUTES)


def due(now: datetime) -> tuple[Any, ...]:
    return (
        col(Delivery.channel) == constants.CHANNEL_EMAIL,
        col(Delivery.status) == constants.STATUS_PENDING,
        col(Delivery.next_attempt_at) <= now,
    )


async def claim_batch(
    db: Any, now: datetime, limit: int = constants.DELIVERY_BATCH
) -> list[Delivery]:
    """Take up to ``limit`` due ``pending`` email rows of the bound tenant; never commits."""
    await db.execute(
        update(Delivery)
        .where(*due(now), col(Delivery.attempts) >= constants.MAX_ATTEMPTS)
        .values(status=constants.STATUS_FAILED, error_code=constants.ERR_LEASE_EXPIRED)
        .execution_options(synchronize_session=False)
    )
    if limit <= 0:
        return []
    stmt = (
        select(Delivery)
        .where(*due(now), col(Delivery.attempts) < constants.MAX_ATTEMPTS)
        .order_by(col(Delivery.next_attempt_at), col(Delivery.id))
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    for row in rows:
        row.attempts += 1
        row.next_attempt_at = now + _LEASE
    await db.flush()
    return rows
