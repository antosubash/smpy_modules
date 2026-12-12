"""Claim due delivery rows (email and push) before sending them.

A claim bumps ``attempts`` and pushes ``next_attempt_at`` ahead by the lease,
and the caller commits it *before* anything is sent. A worker killed between
the send and marking the row ``sent`` therefore sends it again at most once
more, after the lease, and a row whose leases keep running out stops at
:data:`~sm_notifications.core.constants.MAX_ATTEMPTS` as ``failed``.
On Postgres the rows are read ``FOR UPDATE SKIP LOCKED``, so two workers
never take the same row; SQLite has a single writer.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.models import Delivery

__all__ = ["claim_batch", "due", "release_claimed"]

_LEASE = timedelta(minutes=constants.CLAIM_LEASE_MINUTES)


def due(now: datetime) -> tuple[Any, ...]:
    return (
        col(Delivery.channel).in_(constants.DELIVERY_CHANNELS),
        col(Delivery.status) == constants.STATUS_PENDING,
        col(Delivery.next_attempt_at) <= now,
    )


async def claim_batch(
    db: Any, now: datetime, limit: int = constants.DELIVERY_BATCH
) -> list[Delivery]:
    """Take up to ``limit`` due ``pending`` delivery rows of the bound tenant; never commits."""
    # Leave next_attempt_at as the lease deadline (when the final attempt expired),
    # not the sweep time, so a delayed sweep never displaces genuinely newer failures.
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


async def release_claimed(
    db: Any, claimed: Sequence[tuple[Any, int, datetime]], *, at: datetime
) -> int:
    """After a failure that is no send's (a directory or database error): hand the rows
    back unsent, due now, the attempt refunded. ``claimed`` is ``(id, attempts, lease)``
    as the claim made them; the fence also needs the row's ``next_attempt_at`` to be that
    lease, so a row this pass already retried or finished is left as it is."""
    await db.rollback()
    released = 0
    for row_id, attempts, lease in claimed:
        result = await db.execute(
            update(Delivery)
            .where(
                col(Delivery.id) == row_id,
                col(Delivery.attempts) == attempts,
                col(Delivery.status) == constants.STATUS_PENDING,
                col(Delivery.next_attempt_at) == lease,
            )
            .values(attempts=attempts - 1, next_attempt_at=at)
            .execution_options(synchronize_session=False)
        )
        released += int(result.rowcount == 1)  # type: ignore[attr-defined]
    await db.commit()
    return released
