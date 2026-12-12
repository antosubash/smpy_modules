"""Claim fencing and batch triage helpers for email delivery."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import func, select, update
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.core.settings import tenant_immediate_per_hour
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.delivery.runtime import DeliveryRuntime
from sm_notifications.models import Delivery, Notification
from sm_notifications.preferences.resolve import email_refused


class Claim(NamedTuple):
    id: Any
    attempts: int
    user_id: str
    notification_id: Any
    lease: datetime
    channel: str = constants.CHANNEL_EMAIL


async def write_one(db: Any, claim: Claim, **values: Any) -> bool:
    """Update one row only while it is still this pass's claim; ``True`` when it was."""
    return await write_many(db, (claim,), **values) == 1


def after_failure(claim: Claim, code: str, at: datetime) -> dict[str, Any]:
    """Compute retry backoff or terminal failure column updates for a failed delivery attempt."""
    if claim.attempts >= constants.MAX_ATTEMPTS:
        return {"status": constants.STATUS_FAILED, "error_code": code, "next_attempt_at": at}
    backoff = constants.BACKOFF_MINUTES
    wait = backoff[min(claim.attempts, len(backoff)) - 1]
    return {"error_code": code, "next_attempt_at": at + timedelta(minutes=wait)}


async def write_many(db: Any, claims: Sequence[Claim], **values: Any) -> int:
    """Batch-update claims fenced on ``attempts``, ``next_attempt_at`` lease, and ``pending``."""
    by_fence: dict[tuple[int, datetime], list[Any]] = defaultdict(list)
    for claim in claims:
        by_fence[(claim.attempts, claim.lease)].append(claim.id)
    changed = 0
    for (attempts, lease), ids in by_fence.items():
        result = await db.execute(
            update(Delivery)
            .where(
                col(Delivery.id).in_(ids),
                col(Delivery.attempts) == attempts,
                col(Delivery.next_attempt_at) == lease,
                col(Delivery.status) == constants.STATUS_PENDING,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        changed += int(result.rowcount or 0)  # type: ignore[attr-defined]
    return changed


def _digestible(kind: str) -> bool:
    from sm_notifications.contracts.kinds import get_kind

    try:
        return get_kind(kind).digestible
    except KeyError:  # not registered in this process: the cap applies
        return True


async def _sent_recently(
    db: Any,
    users: set[str],
    now: datetime,
    *,
    channel: str = constants.CHANNEL_EMAIL,
) -> Counter[str]:
    since = now - timedelta(minutes=constants.RATE_WINDOW_MINUTES)
    rows = await db.execute(
        select(col(Delivery.user_id), func.count())
        .where(
            col(Delivery.channel) == channel,
            col(Delivery.status) == constants.STATUS_SENT,
            col(Delivery.via_digest).is_(False),  # a digest is not an immediate email
            col(Delivery.sent_at) >= since,
            col(Delivery.user_id).in_(sorted(users)),
        )
        .group_by(col(Delivery.user_id))
    )
    return Counter({user: int(n) for user, n in rows.all()})


async def _notes(db: Any, claims: Sequence[Claim]) -> dict[Any, Notification]:
    ids = sorted({c.notification_id for c in claims}, key=str)
    found = await db.execute(select(Notification).where(col(Notification.id).in_(ids)))
    return {n.id: n for n in found.scalars().all()}


async def triage(
    db: Any,
    runtime: DeliveryRuntime,
    claims: Sequence[Claim],
    now: datetime,
    stats: Any,
    *,
    immediate_per_hour: int | None = None,
) -> list[tuple[Claim, Notification, str]]:
    """Skip the unreachable, move the over-cap to the digest; the rest, to send."""
    users = {c.user_id for c in claims}
    tenant = bound_tenant()
    found = await runtime.lookup(db, tenant_id=tenant, user_ids=users)
    notes = await _notes(db, claims)
    refused = await email_refused(db, {(n.user_id, n.kind) for n in notes.values()})
    recent = await _sent_recently(db, users, now)
    cap = (
        immediate_per_hour
        if immediate_per_hour is not None
        else await tenant_immediate_per_hour(db, tenant, runtime.settings.immediate_per_hour)
    )
    skips: dict[str, list[Claim]] = defaultdict(list)
    demotes: list[Claim] = []
    queue: list[tuple[Claim, Notification, str]] = []
    for claim in claims:
        note = notes.get(claim.notification_id)
        address = found.emails.get(claim.user_id)
        if note is None:
            skips[constants.ERR_NO_NOTIFICATION].append(claim)
        elif address is None:
            skips[found.skipped.get(claim.user_id, constants.ERR_NO_USER)].append(claim)
        elif (note.user_id, note.kind) in refused:
            skips[constants.ERR_EMAIL_OFF].append(claim)
        elif recent[claim.user_id] >= cap and _digestible(note.kind):
            demotes.append(claim)
        else:
            recent[claim.user_id] += 1
            queue.append((claim, note, address))
    for code, grouped in skips.items():
        stats.skipped += await write_many(
            db, grouped, status=constants.STATUS_SKIPPED, error_code=code
        )
    if demotes:
        stats.demoted += await write_many(db, demotes, status=constants.STATUS_DIGEST)
    await db.commit()
    return queue
