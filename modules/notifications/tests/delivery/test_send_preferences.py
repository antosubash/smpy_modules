"""The recipient's preferences are read again at send time (as the digest does)."""

from __future__ import annotations

from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery, Preference, UserSettings
from sqlalchemy import select

from tests.delivery.support import FakeRuntime, add_pending

EMAILS = {u: f"{u}@example.com" for u in ("mode_off", "kind_off", "in_app_off", "other", "ok")}


async def test_a_preference_turned_off_since_stops_the_row(db, captured_mail):
    now = utcnow()
    for user in EMAILS:
        await add_pending(db, user, at=now)
    db.add(UserSettings(user_id="mode_off", email_mode="off"))
    db.add(Preference(user_id="kind_off", kind="demo.k", channel="email", enabled=False))
    db.add(Preference(user_id="in_app_off", kind="demo.k", channel="in_app", enabled=False))
    # another kind's choice does not apply to this row
    db.add(Preference(user_id="other", kind="demo.other", channel="email", enabled=False))
    db.add(UserSettings(user_id="ok", email_mode="daily"))  # daily still sends what is queued
    await db.commit()
    claimed = await claim_batch(db, now)
    await db.commit()
    stats = await deliver_batch(FakeRuntime(EMAILS), db, claimed, now=now)
    assert (stats.sent, stats.skipped) == (2, 3)
    assert sorted(m.to for m in captured_mail.messages) == ["ok@example.com", "other@example.com"]
    rows = {r.user_id: r for r in (await db.execute(select(Delivery))).scalars().all()}
    for user in ("mode_off", "kind_off", "in_app_off"):
        await db.refresh(rows[user])
        assert (rows[user].status, rows[user].error_code) == ("skipped", "email_off")
