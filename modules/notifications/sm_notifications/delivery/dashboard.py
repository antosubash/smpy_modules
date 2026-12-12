"""Admin delivery dashboard queries and retry action (tenant-scoped)."""

from __future__ import annotations

import uuid
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.delivery.kick import kick_after_commit
from sm_notifications.models import Delivery, Notification

__all__ = [
    "DeliveryNotFailedError",
    "DeliveryNotFoundError",
    "delivery_dashboard",
    "retry_delivery",
]


class DeliveryNotFoundError(Exception):
    """The delivery row does not exist in the current tenant."""


class DeliveryNotFailedError(Exception):
    """Only rows in ``failed`` status can be retried."""


async def delivery_dashboard(
    db: AsyncSession,
    *,
    failure_limit: int = constants.DASHBOARD_FAILURE_LIMIT,
) -> dict[str, Any]:
    """Return status counts, skipped-reason breakdown, and recent failures for the bound tenant."""
    status_rows = (
        await db.execute(
            select(col(Delivery.status), func.count()).group_by(col(Delivery.status))
        )
    ).all()
    counts_by_status = {status: int(total) for status, total in status_rows}
    counts = {
        constants.STATUS_PENDING: counts_by_status.get(constants.STATUS_PENDING, 0),
        constants.STATUS_DIGEST: counts_by_status.get(constants.STATUS_DIGEST, 0),
        constants.STATUS_SENT: counts_by_status.get(constants.STATUS_SENT, 0),
        constants.STATUS_FAILED: counts_by_status.get(constants.STATUS_FAILED, 0),
        constants.STATUS_SKIPPED: counts_by_status.get(constants.STATUS_SKIPPED, 0),
    }

    skipped_rows = (
        await db.execute(
            select(col(Delivery.error_code), func.count())
            .where(col(Delivery.status) == constants.STATUS_SKIPPED)
            .group_by(col(Delivery.error_code))
        )
    ).all()
    skipped_reasons = sorted(
        (
            {"reason": code or constants.ERR_UNKNOWN, "count": int(total)}
            for code, total in skipped_rows
        ),
        key=lambda item: (-item["count"], item["reason"]),
    )

    failure_rows = (
        await db.execute(
            select(
                col(Delivery.id),
                col(Notification.kind),
                col(Delivery.channel),
                col(Delivery.error_code),
                col(Delivery.attempts),
                col(Delivery.next_attempt_at),
                col(Notification.created_at),
            )
            .outerjoin(Notification, col(Delivery.notification_id) == col(Notification.id))
            .where(col(Delivery.status) == constants.STATUS_FAILED)
            .order_by(col(Delivery.next_attempt_at).desc(), col(Delivery.id).desc())
            .limit(failure_limit)
        )
    ).all()
    recent_failures = [
        {
            "id": str(row_id),
            "kind": kind,
            "channel": channel,
            "error_code": error_code or constants.ERR_UNKNOWN,
            "attempts": int(attempts),
            "last_attempt_at": last_attempt_at.isoformat(),
            "created_at": created_at.isoformat() if created_at is not None else None,
        }
        for row_id, kind, channel, error_code, attempts, last_attempt_at, created_at in failure_rows
    ]

    return {
        "counts": counts,
        "skipped_reasons": skipped_reasons,
        "recent_failures": recent_failures,
    }


async def retry_delivery(db: AsyncSession, delivery_id: uuid.UUID) -> None:
    """Reset a ``failed`` delivery row to ``pending`` and kick delivery after commit."""
    result = await db.execute(
        update(Delivery)
        .where(
            col(Delivery.id) == delivery_id,
            col(Delivery.status) == constants.STATUS_FAILED,
        )
        .values(
            status=constants.STATUS_PENDING,
            attempts=0,
            next_attempt_at=utcnow(),
            error_code=None,
        )
        .execution_options(synchronize_session=False)
    )
    if int(result.rowcount or 0) == 1:  # type: ignore[attr-defined]
        kick_after_commit(db)
        await db.commit()
        return

    exists = await db.scalar(select(col(Delivery.id)).where(col(Delivery.id) == delivery_id))
    if exists is None:
        raise DeliveryNotFoundError
    raise DeliveryNotFailedError
