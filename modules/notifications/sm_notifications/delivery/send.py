"""Send a claimed batch of email rows (one tenant, already committed as claimed).

For each row, in order:

1. **skipped** for the whole batch when ``email_enabled`` is off (``email_disabled``: the
   admin kill switch, read at send time, so rows written before it was turned off never go
   out and nothing piles up for when it is turned back on), or when the mail sender only
   logs (``no_transport``, ``delivers_email`` false): nothing piles up in a host without mail;
2. **skipped** with the runtime's reason when the recipient is missing, inactive,
   unverified, has no address or is not a member of the tenant
   (``no_notification`` when its notification is gone), or ``email_off`` when the
   recipient has since turned this email off (mode ``off``, the kind's email or in-app);
3. **digest** when the recipient already got ``immediate_per_hour`` emails in the
   last hour (counting this batch) and the kind is digestible (an unknown kind is);
4. rendered and sent under ``SEND_TIMEOUT_SECONDS``: success is ``sent`` and committed
   at once; a failure is ``pending`` again after the backoff (1, 5, 15, 60 minutes),
   and the fifth one is ``failed``.

No send starts more than ``BATCH_SECONDS`` into the batch, so every send ends inside the
claim's lease: the rows left are handed back (``pending``, due now, the attempt refunded)
for the next tick, never re-claimed by another worker while this one still holds them.
Every write is fenced on the row still being ``pending`` with the ``attempts`` this pass
claimed it with, so a row someone else has claimed since is never overwritten.

The log names the tenant, the delivery id and the exception **class**: never an
address or an exception message (a relay's reply can quote the address).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from simple_module_core.mailer.mail import MailSender, resolve_mail_sender
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import func, select, update
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.delivery.message import render_one
from sm_notifications.delivery.runtime import DeliveryRuntime
from sm_notifications.models import Delivery, Notification
from sm_notifications.preferences.resolve import email_refused

__all__ = ["DeliveryStats", "deliver_batch", "release_claimed"]

logger = logging.getLogger(__name__)

_wall = utcnow
"""The time each send is stamped with (``sent_at``, the backoff's base); tests replace it."""
_clock = time.monotonic
"""Measures the batch against ``BATCH_SECONDS``; tests replace it."""


@dataclass
class DeliveryStats:
    sent: int = 0
    skipped: int = 0
    demoted: int = 0
    """Over the hourly cap: moved to the digest."""
    retried: int = 0
    failed: int = 0
    released: int = 0
    """Not sent before the batch's deadline: handed back for the next tick."""

    def __add__(self, other: DeliveryStats) -> DeliveryStats:
        return DeliveryStats(
            self.sent + other.sent,
            self.skipped + other.skipped,
            self.demoted + other.demoted,
            self.retried + other.retried,
            self.failed + other.failed,
            self.released + other.released,
        )


class _Claim(NamedTuple):
    id: Any
    attempts: int
    user_id: str
    notification_id: Any


async def _write(db: Any, claim: _Claim, **values: Any) -> bool:
    """Update the row only while it is still this pass's claim; ``True`` when it was."""
    result = await db.execute(
        update(Delivery)
        .where(
            col(Delivery.id) == claim.id,
            col(Delivery.attempts) == claim.attempts,
            col(Delivery.status) == constants.STATUS_PENDING,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


def _after_failure(claim: _Claim, code: str, at: datetime) -> dict[str, Any]:
    if claim.attempts >= constants.MAX_ATTEMPTS:
        return {"status": constants.STATUS_FAILED, "error_code": code}
    backoff = constants.BACKOFF_MINUTES
    wait = backoff[min(claim.attempts, len(backoff)) - 1]
    return {"error_code": code, "next_attempt_at": at + timedelta(minutes=wait)}


def _digestible(kind: str) -> bool:
    from sm_notifications.contracts.kinds import get_kind

    try:
        return get_kind(kind).digestible
    except KeyError:  # not registered in this process: the cap applies
        return True


async def _sent_recently(db: Any, users: set[str], now: datetime) -> Counter[str]:
    since = now - timedelta(minutes=constants.RATE_WINDOW_MINUTES)
    rows = await db.execute(
        select(col(Delivery.user_id), func.count())
        .where(
            col(Delivery.channel) == constants.CHANNEL_EMAIL,
            col(Delivery.status) == constants.STATUS_SENT,
            col(Delivery.via_digest).is_(False),  # a digest is not an immediate email
            col(Delivery.sent_at) >= since,
            col(Delivery.user_id).in_(sorted(users)),
        )
        .group_by(col(Delivery.user_id))
    )
    return Counter({user: int(n) for user, n in rows.all()})


async def _notes(db: Any, claims: Sequence[_Claim]) -> dict[Any, Notification]:
    ids = sorted({c.notification_id for c in claims}, key=str)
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
    db: Any, sender: MailSender, runtime: DeliveryRuntime, claim: _Claim,
    note: Notification, address: str, stats: DeliveryStats,
) -> None:  # fmt: skip
    try:
        message = render_one(note, runtime.public_base_url, runtime.locale, to=address)
    except Exception as exc:  # a bad address or a rendering bug: this row only
        code: str | None = constants.ERR_RENDER_FAILED
        logger.warning(
            "notifications: render failed (%s) delivery=%s", type(exc).__name__, claim.id
        )
    else:
        code = await _transport(sender, message)
    at = _wall()
    if code is None:
        values: dict[str, Any] = {
            "status": constants.STATUS_SENT, "sent_at": at, "error_code": None,
        }  # fmt: skip
    else:
        values = _after_failure(claim, code, at)
        logger.warning(
            "notifications: send %s tenant=%s delivery=%s", code, bound_tenant(), claim.id
        )
    if not await _write(db, claim, **values):
        logger.warning("notifications: delivery=%s was claimed again meanwhile", claim.id)
    elif code is None:
        stats.sent += 1
    elif values.get("status") == constants.STATUS_FAILED:
        stats.failed += 1
    else:
        stats.retried += 1
    await db.commit()  # right after the send: a retry repeats one email, never more


async def _release(db: Any, claims: Sequence[_Claim], stats: DeliveryStats) -> None:
    """Hand rows back unsent: due now, the claim's attempt refunded."""
    at = _wall()
    for claim in claims:
        if await _write(db, claim, attempts=claim.attempts - 1, next_attempt_at=at):
            stats.released += 1
    await db.commit()


async def release_claimed(
    db: Any, claimed: Sequence[tuple[Any, int, datetime]], stats: DeliveryStats
) -> None:
    """After a failure that is no send's (a directory or database error): hand the rows
    back unsent, due now, the attempt refunded. ``claimed`` is ``(id, attempts, lease)``
    as the claim made them; the fence also needs the row's ``next_attempt_at`` to be that
    lease, so a row this pass already retried or finished is left as it is."""
    await db.rollback()
    at = _wall()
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
        stats.released += int(result.rowcount == 1)  # type: ignore[attr-defined]
    await db.commit()


async def _skip_all(
    db: Any, claims: Sequence[_Claim], code: str, stats: DeliveryStats
) -> DeliveryStats:
    for claim in claims:
        stats.skipped += int(
            await _write(db, claim, status=constants.STATUS_SKIPPED, error_code=code)
        )
    await db.commit()
    return stats


async def _triage(
    db: Any, runtime: DeliveryRuntime, claims: Sequence[_Claim], now: datetime,
    stats: DeliveryStats,
) -> list[tuple[_Claim, Notification, str]]:  # fmt: skip
    """Skip the unreachable, move the over-cap to the digest; the rest, to send."""
    users = {c.user_id for c in claims}
    found = await runtime.lookup(db, tenant_id=bound_tenant(), user_ids=users)
    notes = await _notes(db, claims)
    refused = await email_refused(db, {(n.user_id, n.kind) for n in notes.values()})
    recent = await _sent_recently(db, users, now)
    cap = runtime.settings.immediate_per_hour
    queue: list[tuple[_Claim, Notification, str]] = []
    for claim in claims:
        note = notes.get(claim.notification_id)
        address = found.emails.get(claim.user_id)
        if note is None or address is None or (note.user_id, note.kind) in refused:
            code = (
                constants.ERR_NO_NOTIFICATION
                if note is None
                else found.skipped.get(claim.user_id, constants.ERR_NO_USER)
                if address is None
                else constants.ERR_EMAIL_OFF
            )
            if await _write(db, claim, status=constants.STATUS_SKIPPED, error_code=code):
                stats.skipped += 1
        elif recent[claim.user_id] >= cap and _digestible(note.kind):
            if await _write(db, claim, status=constants.STATUS_DIGEST):
                stats.demoted += 1
        else:
            recent[claim.user_id] += 1
            queue.append((claim, note, address))
    await db.commit()
    return queue


async def deliver_batch(
    runtime: DeliveryRuntime,
    db: Any,
    deliveries: Sequence[Delivery],
    *,
    now: datetime | None = None,
    started: float | None = None,
) -> DeliveryStats:
    """Send ``deliveries`` (claimed by :func:`~.claim.claim_batch` and committed); ``now`` is
    the claim's time (the hourly window), each send is stamped with its own. ``started``
    is the ``_clock()`` reading taken just before the claim, so ``BATCH_SECONDS`` counts
    from the start of the lease (default: now)."""
    stats = DeliveryStats()
    if not deliveries:
        return stats
    started = _clock() if started is None else started
    now = now or _wall()
    claims = [_Claim(r.id, r.attempts, r.user_id, r.notification_id) for r in deliveries]
    sender = await resolve_mail_sender(db)
    if not runtime.settings.email_enabled:
        return await _skip_all(db, claims, constants.ERR_EMAIL_DISABLED, stats)
    if not getattr(sender, "delivers_email", False):
        return await _skip_all(db, claims, constants.ERR_NO_TRANSPORT, stats)
    queue = await _triage(db, runtime, claims, now, stats)
    for i, (claim, note, address) in enumerate(queue):
        if _clock() - started >= constants.BATCH_SECONDS:
            await _release(db, [c for c, _, _ in queue[i:]], stats)
            break
        await _send_one(db, sender, runtime, claim, note, address, stats)
    return stats
