"""Tests for Web Push delivery fan-out, cap, preferences, 404/410 pruning, retries & dashboard."""

from __future__ import annotations

import os
from datetime import timedelta

from cryptography.hazmat.primitives.asymmetric import ec
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.contracts import NotificationKind, notify, register_kind
from sm_notifications.core import constants, crypto, settings, teardown
from sm_notifications.delivery import push_send
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.dashboard import delivery_dashboard, retry_delivery
from sm_notifications.delivery.push_crypto import (
    b64u_encode,
    generate_vapid_keypair,
    public_key_b64u,
)
from sm_notifications.delivery.push_transport import PushStatus
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery, Notification, PushSubscription
from sm_notifications.models.push_subscription import endpoint_hash
from sm_notifications.preferences import service as pref_service
from sqlalchemy import select
from sqlmodel import col

from tests.delivery.support import FakeRuntime


def _make_sub(user_id: str, suffix: str) -> PushSubscription:
    key = ec.generate_private_key(ec.SECP256R1())
    ep = f"https://push.example.com/send/{suffix}"
    return PushSubscription(
        user_id=user_id,
        endpoint=ep,
        endpoint_hash=endpoint_hash(ep),
        p256dh=public_key_b64u(key.public_key()),
        auth=b64u_encode(os.urandom(16)),
        created_at=utcnow(),
    )


def _vapid_runtime(emails: dict[str, str], *, enabled: bool = True) -> FakeRuntime:
    pub, priv = generate_vapid_keypair()
    rt = FakeRuntime(emails)
    rt.settings = settings.NotificationsSettings(
        email_enabled=True,
        push_enabled=enabled,
        vapid_public_key=pub,
        vapid_private_key=crypto.encrypt_value(priv, secret=rt.signing_secret),
        vapid_subject="mailto:ops@example.com",
    )
    return rt


async def _add_push_delivery(db, user_id: str, *, kind: str = "demo.k", at=None) -> Delivery:
    note = Notification(user_id=user_id, kind=kind, title="Ping", body="Hello", link="/inbox")
    db.add(note)
    await db.flush()
    row = Delivery(
        notification_id=note.id,
        user_id=user_id,
        channel=constants.CHANNEL_PUSH,
        status=constants.STATUS_PENDING,
    )
    if at is not None:
        row.next_attempt_at = at
    db.add(row)
    await db.flush()
    return row


async def test_notify_enqueues_push_only_when_configured_subscribed_and_enabled(db):
    register_kind(NotificationKind("push.demo", "push.demo.label"))
    pub, priv = generate_vapid_keypair()
    settings.install(
        settings.NotificationsServices(
            settings=settings.NotificationsSettings(
                email_enabled=False,
                push_enabled=True,
                vapid_public_key=pub,
                vapid_private_key=priv,
                vapid_subject="mailto:ops@example.com",
            )
        )
    )
    db.add(_make_sub("u1", "dev1"))
    db.add(_make_sub("u2", "dev2"))
    await db.flush()
    # Turn push off for u2 on this kind.
    await pref_service.write(
        db, "u2", "immediate", {"push.demo": {"in_app": True, "email": True, "push": False}}
    )

    await notify(db, recipients=["u1", "u2", "u3"], kind="push.demo", title="Hi")
    rows = (
        await db.execute(select(Delivery).where(col(Delivery.channel) == constants.CHANNEL_PUSH))
    ).scalars().all()
    # Only u1 has push enabled + a subscription; u2 opted out, u3 has no subscription.
    assert [r.user_id for r in rows] == ["u1"]


async def test_push_fanout_delivers_and_prunes_stale_410_subscription(db, monkeypatch):
    rt = _vapid_runtime({"u1": "u1@example.com"})
    sub_ok = _make_sub("u1", "ok")
    sub_gone = _make_sub("u1", "gone")
    db.add_all([sub_ok, sub_gone])
    row = await _add_push_delivery(db, "u1", at=utcnow() - timedelta(seconds=1))
    await db.commit()

    seen: list[str] = []

    async def _fake_send(**kwargs):
        seen.append(kwargs["endpoint"])
        return PushStatus.GONE if kwargs["endpoint"].endswith("/gone") else PushStatus.SENT

    monkeypatch.setattr(push_send, "_send_push", _fake_send)
    claimed = await claim_batch(db, utcnow())
    await db.commit()
    stats = await deliver_batch(rt, db, claimed)

    assert stats.sent == 1
    assert len(seen) == 2
    await db.refresh(row)
    assert row.status == constants.STATUS_SENT
    remaining = (await db.execute(select(PushSubscription))).scalars().all()
    assert [s.id for s in remaining] == [sub_ok.id]
    await db.refresh(remaining[0])
    assert remaining[0].last_used_at is not None


async def test_push_all_gone_marks_skipped_and_prunes(db, monkeypatch):
    rt = _vapid_runtime({"u1": "u1@example.com"})
    db.add(_make_sub("u1", "gone-only"))
    row = await _add_push_delivery(db, "u1", at=utcnow() - timedelta(seconds=1))
    await db.commit()

    async def _gone(**_kwargs):
        return PushStatus.GONE

    monkeypatch.setattr(push_send, "_send_push", _gone)
    claimed = await claim_batch(db, utcnow())
    await db.commit()
    stats = await deliver_batch(rt, db, claimed)

    assert stats.skipped == 1
    await db.refresh(row)
    assert row.status == constants.STATUS_SKIPPED
    assert row.error_code == constants.ERR_NO_SUBSCRIPTIONS
    assert (await db.execute(select(PushSubscription))).scalars().all() == []


async def test_push_transient_retries_and_dashboard_retry(db, monkeypatch):
    rt = _vapid_runtime({"u1": "u1@example.com"})
    db.add(_make_sub("u1", "flaky"))
    row = await _add_push_delivery(db, "u1", at=utcnow() - timedelta(seconds=1))
    row.attempts = constants.MAX_ATTEMPTS - 1
    await db.commit()

    async def _boom(**_kwargs):
        return PushStatus.TRANSIENT

    monkeypatch.setattr(push_send, "_send_push", _boom)
    claimed = await claim_batch(db, utcnow())
    await db.commit()
    stats = await deliver_batch(rt, db, claimed)
    assert stats.failed == 1

    dash = await delivery_dashboard(db)
    assert dash["counts"]["failed"] == 1
    assert dash["recent_failures"][0]["channel"] == constants.CHANNEL_PUSH
    assert dash["recent_failures"][0]["error_code"] == constants.ERR_SEND_FAILED

    await retry_delivery(db, row.id)
    await db.refresh(row)
    assert row.status == constants.STATUS_PENDING
    assert row.attempts == 0


async def test_push_respects_hourly_cap_preferences_and_kill_switch(db, monkeypatch):
    rt = _vapid_runtime({"u1": "u1@example.com", "u2": "u2@example.com"})
    rt.settings.immediate_per_hour = 1
    db.add_all([_make_sub("u1", "c1"), _make_sub("u2", "c2")])
    await pref_service.write(
        db, "u2", "immediate", {"demo.k": {"in_app": True, "email": True, "push": False}}
    )
    now = utcnow()
    r1 = await _add_push_delivery(db, "u1", at=now - timedelta(seconds=3))
    r2 = await _add_push_delivery(db, "u1", at=now - timedelta(seconds=2))
    r3 = await _add_push_delivery(db, "u2", at=now - timedelta(seconds=1))
    await db.commit()

    async def _ok(**_kwargs):
        return PushStatus.SENT

    monkeypatch.setattr(push_send, "_send_push", _ok)
    claimed = await claim_batch(db, now)
    await db.commit()
    stats = await deliver_batch(rt, db, claimed, now=now)
    assert stats.sent == 1
    assert stats.skipped == 2
    await db.refresh(r1)
    await db.refresh(r2)
    await db.refresh(r3)
    assert r1.status == constants.STATUS_SENT
    assert r2.error_code == constants.ERR_CAP_EXCEEDED
    assert r3.error_code == constants.ERR_PUSH_OFF

    # Kill switch skips queued push rows with push_disabled.
    rt.settings.push_enabled = False
    r4 = await _add_push_delivery(db, "u1", at=now - timedelta(seconds=1))
    await db.commit()
    claimed2 = await claim_batch(db, now)
    await db.commit()
    stats2 = await deliver_batch(rt, db, claimed2, now=now)
    assert stats2.skipped == 1
    await db.refresh(r4)
    assert r4.error_code == constants.ERR_PUSH_DISABLED


async def test_teardown_deletes_user_push_subscriptions(sf):
    async with sf() as db:
        db.add(_make_sub("u-gone", "t1"))
        db.add(_make_sub("u-stay", "t2"))
        await db.commit()

    await teardown.delete_user_data(sf, "u-gone")

    async with sf() as db:
        remaining = (await db.execute(select(PushSubscription))).scalars().all()
        assert [s.user_id for s in remaining] == ["u-stay"]
