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
for a later round or tick, never re-claimed by another worker while this one still holds them.
Every write is fenced on the row still being ``pending`` with the ``attempts`` this pass
claimed it with, so a row someone else has claimed since is never overwritten.

The log names the tenant, the delivery id and the exception **class**: never an
address or an exception message (a relay's reply can quote the address).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from simple_module_core.mailer.mail import MailSender, resolve_mail_sender
from simple_module_core.runtime.datetimes import utcnow
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.core.tokens import unsubscribe_link
from sm_notifications.delivery._triage import Claim, triage, write_many, write_one
from sm_notifications.delivery.message import render_one
from sm_notifications.delivery.push_send import deliver_push_batch
from sm_notifications.delivery.runtime import DeliveryRuntime
from sm_notifications.models import Delivery, Notification

__all__ = ["DeliveryStats", "deliver_batch"]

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
    """Not sent before the batch's deadline: handed back for a later round or tick."""

    def __add__(self, other: DeliveryStats) -> DeliveryStats:
        return DeliveryStats(
            self.sent + other.sent,
            self.skipped + other.skipped,
            self.demoted + other.demoted,
            self.retried + other.retried,
            self.failed + other.failed,
            self.released + other.released,
        )


def _after_failure(claim: Claim, code: str, at: datetime) -> dict[str, Any]:
    if claim.attempts >= constants.MAX_ATTEMPTS:
        return {"status": constants.STATUS_FAILED, "error_code": code, "next_attempt_at": at}
    backoff = constants.BACKOFF_MINUTES
    wait = backoff[min(claim.attempts, len(backoff)) - 1]
    return {"error_code": code, "next_attempt_at": at + timedelta(minutes=wait)}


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
    db: Any, sender: MailSender, runtime: DeliveryRuntime, claim: Claim,
    note: Notification, address: str, stats: DeliveryStats,
) -> None:  # fmt: skip
    try:
        unsub = unsubscribe_link(
            runtime,
            tenant_id=bound_tenant(),
            user_id=claim.user_id,
            scope=note.kind,
            now=_wall(),
        )
        message = render_one(
            note, runtime.public_base_url, runtime.locale, to=address, unsubscribe_url=unsub
        )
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
    if not await write_one(db, claim, **values):
        logger.warning("notifications: delivery=%s was claimed again meanwhile", claim.id)
    elif code is None:
        stats.sent += 1
    elif values.get("status") == constants.STATUS_FAILED:
        stats.failed += 1
    else:
        stats.retried += 1
    await db.commit()  # right after the send: a retry repeats one email, never more


async def _release(db: Any, claims: Sequence[Claim], stats: DeliveryStats) -> None:
    """Hand rows back unsent: due now, the claim's attempt refunded."""
    if not claims:
        return
    stats.released += await write_many(
        db, claims, attempts=col(Delivery.attempts) - 1, next_attempt_at=_wall()
    )
    await db.commit()


async def _skip_all(
    db: Any, claims: Sequence[Claim], code: str, stats: DeliveryStats
) -> DeliveryStats:
    stats.skipped += await write_many(db, claims, status=constants.STATUS_SKIPPED, error_code=code)
    await db.commit()
    return stats


async def deliver_batch(
    runtime: DeliveryRuntime,
    db: Any,
    deliveries: Sequence[Delivery],
    *,
    now: datetime | None = None,
    started: float | None = None,
    time_budget: float = constants.BATCH_SECONDS,
    sweep_budget: float | None = None,
    immediate_per_hour: int | None = None,
) -> DeliveryStats:
    """Send claimed ``deliveries``; ``now`` is the claim time (hourly window) and ``started``
    is ``_clock()`` just before the claim. No new send starts once elapsed time reaches
    ``min(time_budget, BATCH_SECONDS)`` (an in-flight send may finish up to
    ``SEND_TIMEOUT_SECONDS`` later, still inside the lease). When ``sweep_budget`` is given,
    the first send may still start if preparation exceeded ``time_budget`` as long as elapsed
    time is below ``min(sweep_budget, BATCH_SECONDS)``, preventing livelock on tiny slices."""
    stats = DeliveryStats()
    if not deliveries:
        return stats
    started = _clock() if started is None else started
    hard_deadline = min(
        constants.BATCH_SECONDS,
        time_budget if sweep_budget is None else sweep_budget,
    )
    slice_deadline = min(time_budget, hard_deadline)
    now = now or _wall()
    claims = [
        Claim(r.id, r.attempts, r.user_id, r.notification_id, r.next_attempt_at, r.channel)
        for r in deliveries
    ]
    email_claims = [c for c in claims if c.channel == constants.CHANNEL_EMAIL]
    push_claims = [c for c in claims if c.channel == constants.CHANNEL_PUSH]

    if email_claims:
        if not runtime.settings.email_enabled:
            await _skip_all(db, email_claims, constants.ERR_EMAIL_DISABLED, stats)
        else:
            sender = await resolve_mail_sender(db)
            if not getattr(sender, "delivers_email", False):
                await _skip_all(db, email_claims, constants.ERR_NO_TRANSPORT, stats)
            else:
                queue = await triage(
                    db, runtime, email_claims, now, stats, immediate_per_hour=immediate_per_hour
                )
                for i, (claim, note, address) in enumerate(queue):
                    limit = hard_deadline if i == 0 else slice_deadline
                    if _clock() - started >= limit:
                        await _release(db, [c for c, _, _ in queue[i:]], stats)
                        break
                    await _send_one(db, sender, runtime, claim, note, address, stats)

    if push_claims:
        await deliver_push_batch(
            runtime,
            db,
            push_claims,
            now=now,
            started=started,
            slice_deadline=slice_deadline,
            hard_deadline=hard_deadline,
            stats=stats,
            wall=_wall,
            clock=_clock,
            immediate_per_hour=immediate_per_hour,
        )
    return stats
