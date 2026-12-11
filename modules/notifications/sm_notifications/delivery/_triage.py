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


async def write_one(db: Any, claim: Claim, **values: Any) -> bool:
    """Update one row only while it is still this pass's claim; ``True`` when it was."""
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


async def write_many(db: Any, claims: Sequence[Claim], **values: Any) -> int:
    """Batch-update claims fenced on ``attempts`` and ``pending`` status."""
    by_attempts: dict[int, list[Any]] = defaultdict(list)
    for claim in claims:
        by_attempts[claim.attempts].append(claim.id)
    changed = 0
    for attempts, ids in by_attempts.items():
        result = await db.execute(
            update(Delivery)
            .where(
                col(Delivery.id).in_(ids),
                col(Delivery.attempts) == attempts,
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


async def _notes(db: Any, claims: Sequence[Claim]) -> dict[Any, Notification]:
    ids = sorted({c.notification_id for c in claims}, key=str)
    found = await db.execute(select(Notification).where(col(Notification.id).in_(ids)))
    return {n.id: n for n in found.scalars().all()}


async def triage(
    db: Any, runtime: DeliveryRuntime, claims: Sequence[Claim], now: datetime, stats: Any
) -> list[tuple[Claim, Notification, str]]:
    """Skip the unreachable, move the over-cap to the digest; the rest, to send."""
    users = {c.user_id for c in claims}
    tenant = bound_tenant()
    found = await runtime.lookup(db, tenant_id=tenant, user_ids=users)
    notes = await _notes(db, claims)
    refused = await email_refused(db, {(n.user_id, n.kind) for n in notes.values()})
    recent = await _sent_recently(db, users, now)
    cap = await tenant_immediate_per_hour(db, tenant, runtime.settings.immediate_per_hour)
    skips: dict[str, list[Claim]] = defaultdict(list)
    demotes: list[Claim] = []
    queue: list[tuple[Claim, Notification, str]] = []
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
            skips[code].append(claim)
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
