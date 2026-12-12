"""Send a claimed batch of Web Push delivery rows (one tenant, already committed as claimed)."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import delete, select, update
from sqlmodel import col

from sm_notifications.core import constants, crypto
from sm_notifications.core.settings import push_configured, tenant_immediate_per_hour
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.delivery._triage import (
    Claim,
    _notes,
    _sent_recently,
    after_failure,
    write_many,
    write_one,
)
from sm_notifications.delivery.push_crypto import load_vapid_private_key, validate_vapid_subject
from sm_notifications.delivery.push_transport import PushStatus, build_push_payload, send_push
from sm_notifications.delivery.runtime import DeliveryRuntime
from sm_notifications.models import Delivery, Notification, PushSubscription
from sm_notifications.preferences.resolve import push_refused

logger = logging.getLogger(__name__)

_send_push = send_push
"""Transport function used for each device send; tests may monkeypatch it."""

_USER_BLOCKED_REASONS = frozenset(
    {constants.ERR_NO_USER, constants.ERR_INACTIVE, constants.ERR_NOT_MEMBER}
)


def _load_vapid(runtime: DeliveryRuntime) -> tuple[ec.EllipticCurvePrivateKey, str, str] | None:
    """Decrypt and validate VAPID credentials; returns ``None`` if unavailable or invalid."""
    settings = runtime.settings
    if not push_configured(settings):
        return None
    prev_provider = crypto._secret_provider
    prev_attached = crypto._attached
    temporarily_bound = False
    if not crypto.has_secret_provider() and runtime.signing_secret:
        crypto.set_secret_provider(lambda: runtime.signing_secret)
        temporarily_bound = True
    try:
        raw_private = crypto.decrypt_value(
            settings.vapid_private_key or "",
            "vapid_private_key",
        )
        private_key = load_vapid_private_key(raw_private)
        subject = validate_vapid_subject(settings.vapid_subject)
    except Exception as exc:
        logger.warning(
            "notifications: push VAPID config unreadable (%s)", type(exc).__name__
        )
        return None
    finally:
        if temporarily_bound:
            crypto._secret_provider = prev_provider
            crypto._attached = prev_attached
    return private_key, settings.vapid_public_key.strip(), subject


async def _subscriptions_for(
    db: Any, users: set[str]
) -> dict[str, list[PushSubscription]]:
    rows = (
        await db.execute(
            select(PushSubscription).where(col(PushSubscription.user_id).in_(sorted(users)))
        )
    ).scalars().all()
    grouped: dict[str, list[PushSubscription]] = defaultdict(list)
    for row in rows:
        grouped[row.user_id].append(row)
    return grouped


async def _triage_push(
    db: Any,
    runtime: DeliveryRuntime,
    claims: Sequence[Claim],
    now: datetime,
    stats: Any,
    *,
    immediate_per_hour: int | None = None,
) -> list[tuple[Claim, Notification, list[PushSubscription]]]:
    users = {c.user_id for c in claims}
    tenant = bound_tenant()
    found = await runtime.lookup(db, tenant_id=tenant, user_ids=users)
    notes = await _notes(db, claims)
    refused = await push_refused(db, {(n.user_id, n.kind) for n in notes.values()})
    subs_by_user = await _subscriptions_for(db, users)
    recent = await _sent_recently(db, users, now, channel=constants.CHANNEL_PUSH)
    cap = (
        immediate_per_hour
        if immediate_per_hour is not None
        else await tenant_immediate_per_hour(db, tenant, runtime.settings.immediate_per_hour)
    )

    skips: dict[str, list[Claim]] = defaultdict(list)
    queue: list[tuple[Claim, Notification, list[PushSubscription]]] = []
    for claim in claims:
        note = notes.get(claim.notification_id)
        if note is None:
            skips[constants.ERR_NO_NOTIFICATION].append(claim)
            continue
        user_skip = found.skipped.get(claim.user_id)
        if user_skip in _USER_BLOCKED_REASONS or (
            claim.user_id not in found.emails and user_skip is None
        ):
            skips[user_skip or constants.ERR_NO_USER].append(claim)
            continue
        if (note.user_id, note.kind) in refused:
            skips[constants.ERR_PUSH_OFF].append(claim)
            continue
        user_subs = subs_by_user.get(claim.user_id)
        if not user_subs:
            skips[constants.ERR_NO_SUBSCRIPTIONS].append(claim)
            continue
        if recent[claim.user_id] >= cap:
            skips[constants.ERR_CAP_EXCEEDED].append(claim)
            continue
        recent[claim.user_id] += 1
        queue.append((claim, note, user_subs))

    for code, grouped in skips.items():
        stats.skipped += await write_many(
            db, grouped, status=constants.STATUS_SKIPPED, error_code=code
        )
    await db.commit()
    return queue


async def _send_one_push(
    db: Any,
    runtime: DeliveryRuntime,
    vapid: tuple[ec.EllipticCurvePrivateKey, str, str],
    claim: Claim,
    note: Notification,
    subs: list[PushSubscription],
    stats: Any,
    *,
    wall: Callable[[], datetime],
    clock: Callable[[], float],
    started: float,
    hard_deadline: float,
) -> None:
    private_key, public_key, subject = vapid
    payload = build_push_payload(note, runtime.public_base_url)
    sent_ids: list[Any] = []
    gone_ids: list[Any] = []
    transient_code: str | None = None

    for sub in subs:
        remaining = hard_deadline - (clock() - started)
        if remaining <= 0:
            transient_code = constants.ERR_SEND_TIMEOUT
            break
        outcome = await _send_push(
            endpoint=sub.endpoint,
            p256dh=sub.p256dh,
            auth=sub.auth,
            payload=payload,
            vapid_private_key=private_key,
            vapid_public_key=public_key,
            vapid_subject=subject,
            timeout=min(constants.SEND_TIMEOUT_SECONDS, remaining),
        )
        if outcome is PushStatus.SENT:
            sent_ids.append(sub.id)
        elif outcome is PushStatus.GONE:
            gone_ids.append(sub.id)
        elif outcome is PushStatus.TIMEOUT:
            transient_code = constants.ERR_SEND_TIMEOUT
        elif outcome is PushStatus.TRANSIENT and transient_code is None:
            transient_code = constants.ERR_SEND_FAILED

    at = wall()
    if gone_ids:
        await db.execute(delete(PushSubscription).where(col(PushSubscription.id).in_(gone_ids)))
    if sent_ids:
        await db.execute(
            update(PushSubscription)
            .where(col(PushSubscription.id).in_(sent_ids))
            .values(last_used_at=at)
            .execution_options(synchronize_session=False)
        )
        values: dict[str, Any] = {
            "status": constants.STATUS_SENT,
            "sent_at": at,
            "error_code": None,
        }
        kind = "sent"
    elif len(gone_ids) == len(subs):
        values = {"status": constants.STATUS_SKIPPED, "error_code": constants.ERR_NO_SUBSCRIPTIONS}
        kind = "skipped"
    elif transient_code is not None:
        values = after_failure(claim, transient_code, at)
        kind = "failed" if values.get("status") == constants.STATUS_FAILED else "retried"
        logger.warning(
            "notifications: push %s tenant=%s delivery=%s",
            transient_code,
            bound_tenant(),
            claim.id,
        )
    else:
        values = {
            "status": constants.STATUS_FAILED,
            "error_code": constants.ERR_PUSH_REJECTED,
            "next_attempt_at": at,
        }
        kind = "failed"
        logger.warning(
            "notifications: push %s tenant=%s delivery=%s",
            constants.ERR_PUSH_REJECTED,
            bound_tenant(),
            claim.id,
        )

    if not await write_one(db, claim, **values):
        logger.warning("notifications: delivery=%s was claimed again meanwhile", claim.id)
    else:
        setattr(stats, kind, getattr(stats, kind) + 1)
    await db.commit()


async def deliver_push_batch(
    runtime: DeliveryRuntime,
    db: Any,
    claims: Sequence[Claim],
    *,
    now: datetime,
    started: float,
    slice_deadline: float,
    hard_deadline: float,
    stats: Any,
    wall: Callable[[], datetime],
    clock: Callable[[], float],
    immediate_per_hour: int | None = None,
) -> None:
    """Deliver claimed Web Push rows, updating ``stats`` in place."""
    if not claims:
        return
    if not runtime.settings.push_enabled:
        stats.skipped += await write_many(
            db, claims, status=constants.STATUS_SKIPPED, error_code=constants.ERR_PUSH_DISABLED
        )
        await db.commit()
        return
    vapid = _load_vapid(runtime)
    if vapid is None:
        stats.skipped += await write_many(
            db,
            claims,
            status=constants.STATUS_SKIPPED,
            error_code=constants.ERR_PUSH_NOT_CONFIGURED,
        )
        await db.commit()
        return
    queue = await _triage_push(
        db, runtime, claims, now, stats, immediate_per_hour=immediate_per_hour
    )
    for i, (claim, note, subs) in enumerate(queue):
        limit = hard_deadline if i == 0 else slice_deadline
        if clock() - started >= limit:
            remaining = [c for c, _, _ in queue[i:]]
            stats.released += await write_many(
                db, remaining, attempts=col(Delivery.attempts) - 1, next_attempt_at=wall()
            )
            await db.commit()
            break
        await _send_one_push(
            db,
            runtime,
            vapid,
            claim,
            note,
            subs,
            stats,
            wall=wall,
            clock=clock,
            started=started,
            hard_deadline=hard_deadline,
        )
