"""Send a claimed batch of email rows (one tenant, already committed as claimed).

For each row, in order:

1. **skipped** (``no_transport``) for the whole batch when the mail sender only logs
   (``delivers_email`` false): nothing piles up in a host without mail;
2. **skipped** with the runtime's reason when the recipient is missing, inactive,
   unverified, has no address or is not a member of the tenant;
3. **digest** when the recipient already got ``immediate_per_hour`` emails in the
   last hour (counting this batch);
4. rendered and sent under ``SEND_TIMEOUT_SECONDS``: success is ``sent`` and committed
   at once; a failure is ``pending`` again after the backoff (1, 5, 15, 60 minutes),
   and the fifth one is ``failed``.

The log names the tenant, the delivery id and the exception **class**: never an
address or an exception message (a relay's reply can quote the address).
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from simple_module_core.mailer.mail import MailSender, resolve_mail_sender
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import func, select
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.core.settings import current_settings
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.delivery.message import render_one
from sm_notifications.delivery.runtime import DeliveryRuntime
from sm_notifications.models import Delivery, Notification

__all__ = ["DeliveryStats", "deliver_batch"]

logger = logging.getLogger(__name__)


@dataclass
class DeliveryStats:
    sent: int = 0
    skipped: int = 0
    demoted: int = 0
    """Over the hourly cap: moved to the digest."""
    retried: int = 0
    failed: int = 0

    def __add__(self, other: DeliveryStats) -> DeliveryStats:
        return DeliveryStats(
            self.sent + other.sent,
            self.skipped + other.skipped,
            self.demoted + other.demoted,
            self.retried + other.retried,
            self.failed + other.failed,
        )


def _skip(row: Delivery, code: str) -> None:
    row.status = constants.STATUS_SKIPPED
    row.error_code = code


def _retry_or_fail(row: Delivery, code: str, now: datetime) -> bool:
    """Back off, or give up after the last attempt; ``True`` when it will be retried."""
    row.error_code = code
    if row.attempts >= constants.MAX_ATTEMPTS:
        row.status = constants.STATUS_FAILED
        return False
    wait = constants.BACKOFF_MINUTES[min(row.attempts, len(constants.BACKOFF_MINUTES)) - 1]
    row.status = constants.STATUS_PENDING
    row.next_attempt_at = now + timedelta(minutes=wait)
    return True


async def _sent_recently(db: Any, users: set[str], now: datetime) -> Counter[str]:
    since = now - timedelta(minutes=constants.RATE_WINDOW_MINUTES)
    rows = await db.execute(
        select(col(Delivery.user_id), func.count())
        .where(
            col(Delivery.channel) == constants.CHANNEL_EMAIL,
            col(Delivery.status) == constants.STATUS_SENT,
            col(Delivery.sent_at) >= since,
            col(Delivery.user_id).in_(sorted(users)),
        )
        .group_by(col(Delivery.user_id))
    )
    return Counter({user: int(n) for user, n in rows.all()})


async def _notes(db: Any, rows: Sequence[Delivery]) -> dict[Any, Notification]:
    ids = sorted({r.notification_id for r in rows}, key=str)
    found = await db.execute(select(Notification).where(col(Notification.id).in_(ids)))
    return {n.id: n for n in found.scalars().all()}


async def _transport(sender: MailSender, message: Any) -> str | None:
    """``None`` when sent, else the error code."""
    try:
        await asyncio.wait_for(sender.send(message), timeout=constants.SEND_TIMEOUT_SECONDS)
    except TimeoutError:
        return constants.ERR_SEND_TIMEOUT
    except Exception:
        return constants.ERR_SEND_FAILED
    return None


async def _send_one(
    db: Any, sender: MailSender, runtime: DeliveryRuntime, row: Delivery,
    note: Notification, address: str, now: datetime, stats: DeliveryStats,
) -> None:  # fmt: skip
    try:
        message = render_one(note, runtime.public_base_url, runtime.locale, to=address)
    except Exception as exc:  # a bad address or a rendering bug: this row only
        code: str | None = constants.ERR_RENDER_FAILED
        logger.warning("notifications: render failed (%s) delivery=%s", type(exc).__name__, row.id)
    else:
        code = await _transport(sender, message)
    if code is None:
        row.status, row.sent_at, row.error_code = constants.STATUS_SENT, now, None
        stats.sent += 1
    else:
        tenant = bound_tenant()
        logger.warning("notifications: send %s tenant=%s delivery=%s", code, tenant, row.id)
        if _retry_or_fail(row, code, now):
            stats.retried += 1
        else:
            stats.failed += 1
    await db.commit()  # right after the send: a retry repeats one email, never more


async def deliver_batch(
    runtime: DeliveryRuntime,
    db: Any,
    deliveries: Sequence[Delivery],
    *,
    now: datetime | None = None,
) -> DeliveryStats:
    """Send ``deliveries`` (claimed by :func:`~.claim.claim_batch` and committed)."""
    stats = DeliveryStats()
    if not deliveries:
        return stats
    now = now or utcnow()
    sender = await resolve_mail_sender(db)
    if not getattr(sender, "delivers_email", False):
        for row in deliveries:
            _skip(row, constants.ERR_NO_TRANSPORT)
        stats.skipped = len(deliveries)
        await db.commit()
        return stats
    users = {r.user_id for r in deliveries}
    found = await runtime.lookup(db, tenant_id=bound_tenant(), user_ids=users)
    notes = await _notes(db, deliveries)
    recent = await _sent_recently(db, users, now)
    cap = current_settings().immediate_per_hour
    queue: list[tuple[Delivery, Notification, str]] = []
    for row in deliveries:
        note = notes.get(row.notification_id)
        address = found.emails.get(row.user_id)
        if note is None or address is None:
            _skip(row, found.skipped.get(row.user_id, constants.ERR_NO_USER))
            stats.skipped += 1
        elif recent[row.user_id] >= cap:
            row.status = constants.STATUS_DIGEST
            stats.demoted += 1
        else:
            recent[row.user_id] += 1
            queue.append((row, note, address))
    await db.commit()
    for row, note, address in queue:
        await _send_one(db, sender, runtime, row, note, address, now, stats)
    return stats
