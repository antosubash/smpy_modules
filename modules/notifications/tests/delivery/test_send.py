from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_test.fakes.mail import CapturedMail
from sm_notifications.contracts import kinds
from sm_notifications.contracts.kinds import NotificationKind, register_kind
from sm_notifications.delivery import send
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery, Notification
from sqlalchemy import select, update

from tests.delivery.support import BASE, Boom, FakeRuntime, add_pending


async def _rows(db):
    rows = (await db.execute(select(Delivery))).scalars().all()
    for r in rows:
        await db.refresh(r)
    return {r.user_id: r for r in rows}


async def _run(db, runtime, now):
    claimed = await claim_batch(db, now)
    await db.commit()
    return await deliver_batch(runtime, db, claimed, now=now)


async def test_sends_and_marks_sent(db, captured_mail):
    now = utcnow()
    await add_pending(db, "u1", title="<script>x</script>", at=now)
    await db.commit()
    stats = await _run(db, FakeRuntime({"u1": "u1@example.com"}), now)
    assert stats.sent == 1
    (msg,) = captured_mail.messages
    assert msg.to == "u1@example.com"
    assert f"{BASE}/x" in msg.text and "/notifications/preferences" in msg.text
    assert "<script>" not in (msg.html or "")
    row = (await _rows(db))["u1"]
    assert row.status == "sent" and row.sent_at is not None and row.error_code is None


async def test_unreachable_recipients_are_skipped(db, captured_mail):
    now = utcnow()
    for user in ("ghost", "off", "unv", "out", "ok"):
        await add_pending(db, user, at=now)
    await db.commit()
    runtime = FakeRuntime(
        {"ok": "ok@example.com"},
        skipped={"off": "inactive", "unv": "unverified", "out": "not_member"},
    )
    stats = await _run(db, runtime, now)
    assert (stats.sent, stats.skipped) == (1, 4)
    rows = await _rows(db)
    assert {u: (r.status, r.error_code) for u, r in rows.items() if u != "ok"} == {
        "ghost": ("skipped", "no_user"),
        "off": ("skipped", "inactive"),
        "unv": ("skipped", "unverified"),
        "out": ("skipped", "not_member"),
    }
    assert [m.to for m in captured_mail.messages] == ["ok@example.com"]


async def test_console_sender_skips_everything(db, sender):
    console = sender(CapturedMail(delivers_email=False))
    now = utcnow()
    await add_pending(db, "u1", at=now)
    await db.commit()
    stats = await _run(db, FakeRuntime({"u1": "u1@example.com"}), now)
    assert stats.skipped == 1 and console.messages == []
    row = (await _rows(db))["u1"]
    assert (row.status, row.error_code) == ("skipped", "no_transport")


async def test_failure_backs_off_then_fails(db, sender, caplog, monkeypatch):
    boom = sender(Boom())
    now = utcnow()
    monkeypatch.setattr(send, "_wall", lambda: now)  # each send is stamped "now"
    await add_pending(db, "u1", at=now)
    await db.commit()
    runtime = FakeRuntime({"u1": "u1@example.com"})
    waits = []
    for _ in range(4):
        stats = await _run(db, runtime, now)
        assert stats.retried == 1
        row = (await _rows(db))["u1"]
        assert (row.status, row.error_code) == ("pending", "send_failed")
        waits.append(round((row.next_attempt_at - now).total_seconds() / 60))
        now = row.next_attempt_at
    assert waits == [1, 5, 15, 60]
    stats = await _run(db, runtime, now)
    assert stats.failed == 1 and boom.calls == 5
    row = (await _rows(db))["u1"]
    assert (row.status, row.attempts) == ("failed", 5)
    assert "u1@example.com" not in caplog.text  # never log a relay's reply


async def test_21st_immediate_email_in_an_hour_falls_to_digest(db, captured_mail):
    now = utcnow()
    for i in range(20):
        await add_pending(db, "u1", status="sent", sent_at=now - timedelta(minutes=i + 1))
    await add_pending(db, "u1", at=now)
    await add_pending(db, "old", status="sent", sent_at=now - timedelta(minutes=61))
    await add_pending(db, "u2", at=now)
    await db.commit()
    stats = await _run(db, FakeRuntime({"u1": "a@example.com", "u2": "b@example.com"}), now)
    assert (stats.sent, stats.demoted) == (1, 1)
    assert [m.to for m in captured_mail.messages] == ["b@example.com"]
    statuses = [
        r.status for r in (await db.execute(select(Delivery).where(Delivery.user_id == "u1")))
        .scalars().all()
    ]  # fmt: skip
    assert statuses.count("digest") == 1


async def test_the_cap_counts_inside_one_batch(db, captured_mail):
    now = utcnow()
    for _ in range(21):
        await add_pending(db, "u1", at=now)
    await db.commit()
    stats = await _run(db, FakeRuntime({"u1": "a@example.com"}), now)
    assert (stats.sent, stats.demoted) == (20, 1)


async def test_empty_batch(db, captured_mail):
    stats = await deliver_batch(FakeRuntime({}), db, [])
    assert stats.sent == stats.skipped == 0


async def test_the_deadline_hands_the_rest_back_unsent(db, captured_mail, monkeypatch):
    now = utcnow()
    for user in ("a", "b", "c"):
        await add_pending(db, user, at=now)
    await db.commit()
    ticks = iter([0.0, 0.0, send.constants.BATCH_SECONDS + 1, 10_000.0, 10_000.0])
    monkeypatch.setattr(send, "_clock", lambda: next(ticks))
    stats = await _run(db, FakeRuntime({u: f"{u}@example.com" for u in "abc"}), now)
    assert (stats.sent, stats.released) == (1, 2)
    assert len(captured_mail.messages) == 1
    rows = await _rows(db)
    released = [r for r in rows.values() if r.status == "pending"]
    assert len(released) == 2
    assert all(r.attempts == 0 and r.next_attempt_at <= utcnow() for r in released)


async def test_a_row_claimed_again_meanwhile_is_not_overwritten(db_state, captured_mail):
    now = utcnow()
    async with db_state.session_factory() as db:
        row = await add_pending(db, "u1", at=now)
        await db.commit()
        claimed = await claim_batch(db, now)
        await db.commit()
        async with db_state.session_factory() as other:  # another worker, past the lease
            await other.execute(update(Delivery).where(Delivery.id == row.id).values(attempts=2))
            await other.commit()
        stats = await deliver_batch(FakeRuntime({"u1": "u1@example.com"}), db, claimed, now=now)
        assert stats.sent == 0
        got = (await _rows(db))["u1"]
        assert (got.status, got.attempts, got.sent_at) == ("pending", 2, None)


@pytest.fixture
def urgent(monkeypatch):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind("demo.k", "demo.k"))
    register_kind(NotificationKind("demo.urgent", "demo.urgent", digestible=False))


async def _over_cap(db, kind, now):
    for i in range(20):
        await add_pending(db, "u1", status="sent", sent_at=now - timedelta(minutes=i + 1))
    row = await add_pending(db, "u1", at=now)
    await db.execute(
        update(Notification).where(Notification.id == row.notification_id).values(kind=kind)
    )
    await db.commit()
    return row


@pytest.mark.usefixtures("urgent")
async def test_a_non_digestible_kind_bypasses_the_cap(db, captured_mail):
    now = utcnow()
    await _over_cap(db, "demo.urgent", now)
    stats = await _run(db, FakeRuntime({"u1": "a@example.com"}), now)
    assert (stats.sent, stats.demoted) == (1, 0)


@pytest.mark.usefixtures("urgent")
async def test_an_unknown_kind_counts_as_digestible(db, captured_mail):
    now = utcnow()
    await _over_cap(db, "gone.kind", now)
    stats = await _run(db, FakeRuntime({"u1": "a@example.com"}), now)
    assert (stats.sent, stats.demoted) == (0, 1)


async def test_a_vanished_notification_is_no_notification(db, captured_mail, monkeypatch):
    """The FK cascade normally removes the row with its notification; a read racing that
    delete can still miss the notification."""
    from sm_notifications.delivery import _triage

    now = utcnow()
    await add_pending(db, "u1", at=now)
    await db.commit()

    async def none_found(db, claims):
        return {}

    monkeypatch.setattr(_triage, "_notes", none_found)
    stats = await _run(db, FakeRuntime({"u1": "u1@example.com"}), now)
    assert stats.skipped == 1 and captured_mail.messages == []
    row = (await _rows(db))["u1"]
    assert (row.status, row.error_code) == ("skipped", "no_notification")


async def test_email_disabled_skips_the_batch_without_resolving_sender(
    db, captured_mail, monkeypatch
):
    """``email_enabled`` off is the admin kill switch, checked before resolving mail sender."""
    now = utcnow()
    await add_pending(db, "u1", at=now)
    await db.commit()

    async def boom(_db):
        raise AssertionError("resolve_mail_sender should not be called when email_enabled is off")

    monkeypatch.setattr(send, "resolve_mail_sender", boom)
    runtime = FakeRuntime({"u1": "u1@example.com"})
    runtime.settings = runtime.settings.model_copy(update={"email_enabled": False})
    stats = await _run(db, runtime, now)
    assert stats.skipped == 1 and stats.sent == 0
    assert captured_mail.messages == []
    row = (await _rows(db))["u1"]
    assert (row.status, row.error_code) == ("skipped", "email_disabled")


async def test_per_tenant_immediate_per_hour_override(db, captured_mail):
    """A tenant-scoped ``sm_notifications.immediate_per_hour`` overrides the system default."""
    from simple_module_db.queries.stored_settings import SCOPE_TENANT, Setting

    async with db.bind.begin() as conn:
        await conn.run_sync(Setting.metadata.create_all)
    db.add(
        Setting(
            scope=SCOPE_TENANT,
            scope_id="default",
            key="sm_notifications.immediate_per_hour",
            value="1",
            value_type="int",
        )
    )
    now = utcnow()
    await add_pending(db, "u1", at=now)
    await add_pending(db, "u1", at=now)
    await db.commit()
    runtime = FakeRuntime({"u1": "u1@example.com"})
    assert runtime.settings.immediate_per_hour == 20
    stats = await _run(db, runtime, now)
    assert (stats.sent, stats.demoted) == (1, 1)
