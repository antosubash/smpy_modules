from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.mailer.mail import install_mail_sender
from simple_module_core.runtime.datetimes import utcnow
from simple_module_test.fakes.mail import CapturedMail
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery
from sqlalchemy import select

from tests.delivery.support import BASE, FakeRuntime, add_pending


@pytest.fixture
def sender():
    """Install a sender for one test and always take it away again."""
    installed = []

    def install(s):
        installed.append(s)
        install_mail_sender(s)
        return s

    yield install
    install_mail_sender(None)


class Boom:
    delivers_email = True

    def __init__(self) -> None:
        self.calls = 0

    async def send(self, message) -> None:
        self.calls += 1
        raise ConnectionError("smtp said no to u@example.com")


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


async def test_failure_backs_off_then_fails(db, sender, caplog):
    boom = sender(Boom())
    now = utcnow()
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
