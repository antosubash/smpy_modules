from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from simple_module_test.fakes.mail import CapturedMail
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.delivery import digest
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.digest import digest_due, run_digest
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery, Notification, Preference, UserSettings
from sqlalchemy import select

from tests.delivery.support import Boom, FakeRuntime, add_pending

AT_HOUR = datetime(2026, 12, 5, 7, 0, 5, tzinfo=UTC)
"""The default ``digest_hour_utc`` (7)."""
OFF_HOUR = AT_HOUR + timedelta(hours=3)


async def _digest_rows(db, user, n, *, created_at=None, kind="demo.k"):
    created_at = created_at or AT_HOUR - timedelta(hours=2)
    for i in range(n):
        note = Notification(
            user_id=user, kind=kind, title=f"Item {i}", body=None, link=None,
            created_at=created_at + timedelta(seconds=i),
        )  # fmt: skip
        db.add(note)
        await db.flush()
        db.add(Delivery(notification_id=note.id, user_id=user, channel="email", status="digest"))
    await db.flush()


async def _settings(db, user, mode="daily", last=None):
    db.add(UserSettings(user_id=user, email_mode=mode, last_digest_at=last))
    await db.flush()


async def _statuses(db, user):
    rows = (await db.execute(select(Delivery).where(Delivery.user_id == user))).scalars().all()
    for r in rows:
        await db.refresh(r)
    return sorted((r.status, r.error_code, r.via_digest) for r in rows)


async def _last(db, user):
    row = (
        await db.execute(select(UserSettings).where(UserSettings.user_id == user))
    ).scalar_one_or_none()
    if row is not None:
        await db.refresh(row)
    return None if row is None else row.last_digest_at


RUNTIME = FakeRuntime({"u": "u@example.com", "v": "v@example.com"})


async def test_a_digest_already_sent_in_this_window_sends_nothing(db, captured_mail):
    """Under 24 h old *and* inside today's window (an earlier run this hour)."""
    await _settings(db, "u", last=AT_HOUR - timedelta(seconds=4))
    await _digest_rows(db, "u", 3)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 0
    assert captured_mail.messages == []
    assert await _statuses(db, "u") == [("digest", None, False)] * 3


async def test_at_most_one_digest_per_window(db, captured_mail):
    """The 07:00 digest went out; old rows at 10:00 the same day wait for tomorrow."""
    await _settings(db, "u", last=AT_HOUR)
    await _digest_rows(db, "u", 2, created_at=OFF_HOUR - timedelta(hours=25))
    await db.commit()
    assert await run_digest(RUNTIME, db, OFF_HOUR) == 0
    assert captured_mail.messages == []


async def test_an_off_hour_catch_up_keeps_the_next_digest_hour(db, captured_mail):
    """A catch-up at 10:00 must not push the user off 07:00 for good: the next day's
    07:00 run is a new window and sends, under 24 h after the catch-up."""
    day_before_catch_up = OFF_HOUR - timedelta(days=1)  # 10:00 the day before
    await _settings(db, "u", last=day_before_catch_up)
    await _digest_rows(db, "u", 2, created_at=AT_HOUR - timedelta(hours=5))
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 1
    assert await _last(db, "u") == AT_HOUR


async def test_a_digest_before_the_hour_is_last_windows(db, captured_mail):
    """05:00 belongs to yesterday's window: today's 07:00 run sends."""
    await _settings(db, "u", last=AT_HOUR - timedelta(hours=2))
    await _digest_rows(db, "u", 1)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 1


async def test_email_disabled_skips_every_waiting_row(db, captured_mail):
    """The admin kill switch: no digest goes out, and nothing piles up for later."""
    runtime = FakeRuntime({"u": "u@example.com", "v": "v@example.com"})
    runtime.settings = runtime.settings.model_copy(update={"email_enabled": False})
    await _settings(db, "u")
    await _digest_rows(db, "u", 2)
    await _settings(db, "v", last=AT_HOUR)  # not due: skipped all the same
    await _digest_rows(db, "v", 1)
    await db.commit()
    assert await run_digest(runtime, db, AT_HOUR) == 0
    assert captured_mail.messages == []
    assert await _statuses(db, "u") == [("skipped", "email_disabled", False)] * 2
    assert await _statuses(db, "v") == [("skipped", "email_disabled", False)]


async def test_at_the_hour_one_email_lists_every_item(db, captured_mail):
    await _settings(db, "u", last=AT_HOUR - timedelta(hours=25))
    await _digest_rows(db, "u", 3)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 1
    (msg,) = captured_mail.messages
    assert msg.to == "u@example.com"
    assert all(f"Item {i}" in msg.text for i in range(3))
    assert "more in your inbox" not in msg.text
    assert await _statuses(db, "u") == [("sent", None, True)] * 3
    assert await _last(db, "u") == AT_HOUR


async def test_sixty_items_list_fifty_and_mark_all_sent(db, captured_mail):
    await _settings(db, "u")
    await _digest_rows(db, "u", 60)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 1
    (msg,) = captured_mail.messages
    assert msg.text.count("- Item ") == 50
    assert "- Item 59\n" in msg.text and "- Item 10\n" in msg.text  # the newest 50
    assert not any(f"- Item {i}\n" in msg.text for i in range(10))
    assert "And 10 more in your inbox." in msg.text
    assert await _statuses(db, "u") == [("sent", None, True)] * 60


async def test_a_user_who_switched_off_gets_the_rows_skipped(db, captured_mail):
    await _settings(db, "u", mode="off")
    await _digest_rows(db, "u", 2)
    await db.commit()
    assert await run_digest(RUNTIME, db, OFF_HOUR) == 0
    assert captured_mail.messages == []
    assert await _statuses(db, "u") == [("skipped", "email_off", False)] * 2


async def test_a_kind_turned_off_since_is_skipped_not_mailed(db, captured_mail):
    await _settings(db, "u")
    await _digest_rows(db, "u", 2, kind="demo.muted")
    await _digest_rows(db, "u", 1, kind="demo.k")
    db.add(Preference(user_id="u", kind="demo.muted", channel="email", enabled=False))
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 1
    (message,) = captured_mail.messages
    assert "Item 0" in message.text and message.text.count("Item") == 1
    assert await _statuses(db, "u") == [
        ("sent", None, True),
        ("skipped", "email_off", False),
        ("skipped", "email_off", False),
    ]


async def test_only_muted_kinds_send_nothing_and_reopen_the_window(db, captured_mail):
    await _settings(db, "u")
    await _digest_rows(db, "u", 2, kind="demo.muted")
    db.add(Preference(user_id="u", kind="demo.muted", channel="in_app", enabled=False))
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 0
    assert captured_mail.messages == []
    assert await _last(db, "u") is None


async def test_off_the_hour_fresh_rows_wait(db, captured_mail):
    await _digest_rows(db, "u", 2, created_at=OFF_HOUR - timedelta(hours=1))
    await db.commit()
    assert await run_digest(RUNTIME, db, OFF_HOUR) == 0
    assert await _statuses(db, "u") == [("digest", None, False)] * 2


async def test_off_the_hour_rows_older_than_a_day_catch_up(db, captured_mail):
    """A missed digest hour (a worker down), or an immediate user's capped rows."""
    await _digest_rows(db, "u", 2, created_at=OFF_HOUR - timedelta(hours=25))
    await db.commit()
    assert await run_digest(RUNTIME, db, OFF_HOUR) == 1
    assert await _statuses(db, "u") == [("sent", None, True)] * 2
    assert await _last(db, "u") == OFF_HOUR  # a settings row was created for the claim


async def test_a_second_run_in_the_same_window_sends_nothing(db, captured_mail):
    await _settings(db, "u")
    await _digest_rows(db, "u", 2)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 1
    await _digest_rows(db, "u", 1)  # arrived after the digest
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR + timedelta(minutes=1)) == 0
    assert len(captured_mail.messages) == 1


async def test_a_lost_claim_sends_nothing(db, captured_mail, monkeypatch):
    """Another run took the user between the read and the claim."""
    await _settings(db, "u")
    await _digest_rows(db, "u", 2)
    await db.commit()

    async def lost(db, user, now, last):
        return False

    monkeypatch.setattr(digest, "_claim", lost)
    assert await run_digest(RUNTIME, db, AT_HOUR) == 0
    assert captured_mail.messages == []
    assert await _statuses(db, "u") == [("digest", None, False)] * 2


async def test_unreachable_recipients_are_skipped(db, captured_mail):
    await _settings(db, "u")
    await _digest_rows(db, "u", 2)
    await db.commit()
    runtime = FakeRuntime({}, skipped={"u": "inactive"})
    assert await run_digest(runtime, db, AT_HOUR) == 0
    assert await _statuses(db, "u") == [("skipped", "inactive", False)] * 2


async def test_console_sender_skips_the_digest(db, sender):
    console = sender(CapturedMail(delivers_email=False))
    await _settings(db, "u")
    await _digest_rows(db, "u", 2)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 0
    assert console.messages == []
    assert await _statuses(db, "u") == [("skipped", "no_transport", False)] * 2


async def test_a_failed_send_keeps_the_rows_and_reopens_the_window(db, sender, caplog):
    sender(Boom())
    last = AT_HOUR - timedelta(hours=30)
    await _settings(db, "u", last=last)
    await _digest_rows(db, "u", 2)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 0
    assert await _statuses(db, "u") == [("digest", None, False)] * 2
    assert await _last(db, "u") == last
    assert "u@example.com" not in caplog.text


async def test_digest_sends_do_not_count_toward_the_hourly_cap(db, captured_mail, monkeypatch):
    monkeypatch.setattr(digest, "_wall", lambda: AT_HOUR)  # sent inside the cap's hour
    await _settings(db, "u")
    await _digest_rows(db, "u", 25)
    await db.commit()
    assert await run_digest(RUNTIME, db, AT_HOUR) == 1
    await add_pending(db, "u", at=AT_HOUR)
    await db.commit()
    claimed = await claim_batch(db, AT_HOUR)
    await db.commit()
    stats = await deliver_batch(RUNTIME, db, claimed, now=AT_HOUR + timedelta(minutes=1))
    assert stats.sent == 1 and stats.demoted == 0


@pytest.mark.unbound_tenant
async def test_digest_due_runs_each_tenant_in_its_scope(sf, captured_mail):
    for tenant, user in (("t1", "u"), ("t2", "v")):
        with tenant_scope(tenant):
            async with sf() as db:
                await _digest_rows(db, user, 2)
                await db.commit()
    runtime = FakeRuntime({"u": "u@example.com", "v": "v@example.com"})

    async def runtime_for(db):
        return runtime

    assert await digest_due(sf, runtime_for=runtime_for, now=AT_HOUR) == 2
    assert sorted(runtime.asked) == [("t1", {"u"}), ("t2", {"v"})]
    assert sorted(m.to for m in captured_mail.messages) == ["u@example.com", "v@example.com"]


@pytest.mark.unbound_tenant
async def test_digest_due_without_a_runtime_does_nothing(sf, captured_mail):
    with tenant_scope("t1"):
        async with sf() as db:
            await _digest_rows(db, "u", 1)
            await db.commit()

    async def runtime_for(db):
        return None

    assert await digest_due(sf, runtime_for=runtime_for, now=AT_HOUR) == 0
    assert captured_mail.messages == []
