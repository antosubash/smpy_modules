from __future__ import annotations

from datetime import timedelta

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db.queries.stored_settings import SCOPE_TENANT, Setting
from sm_notifications.core.settings import tenant_immediate_per_hour
from sm_notifications.delivery._triage import Claim, write_many
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery
from sqlalchemy import select

from .support import Boom, FakeRuntime, add_pending


async def _rows_by_user(db) -> dict[str, Delivery]:
    rows = (await db.execute(select(Delivery))).scalars().all()
    return {row.user_id: row for row in rows}


async def test_per_tenant_immediate_per_hour_override_and_fallbacks(db, captured_mail):
    """Tenant overrides isolate tenants and fall back on missing or invalid values."""
    async with db.bind.begin() as conn:
        await conn.run_sync(Setting.metadata.create_all)
    db.add_all(
        [
            Setting(
                scope=SCOPE_TENANT,
                scope_id="default",
                key="sm_notifications.immediate_per_hour",
                value="1",
                value_type="int",
            ),
            Setting(
                scope=SCOPE_TENANT,
                scope_id="other",
                key="sm_notifications.immediate_per_hour",
                value="5",
                value_type="int",
            ),
            Setting(
                scope=SCOPE_TENANT,
                scope_id="bad-zero",
                key="sm_notifications.immediate_per_hour",
                value="0",
                value_type="int",
            ),
            Setting(
                scope=SCOPE_TENANT,
                scope_id="bad-neg",
                key="sm_notifications.immediate_per_hour",
                value="-3",
                value_type="int",
            ),
            Setting(
                scope=SCOPE_TENANT,
                scope_id="bad-bool",
                key="sm_notifications.immediate_per_hour",
                value="true",
                value_type="bool",
            ),
            Setting(
                scope=SCOPE_TENANT,
                scope_id="bad-str",
                key="sm_notifications.immediate_per_hour",
                value="not-an-int",
                value_type="int",
            ),
        ]
    )
    now = utcnow()
    await add_pending(db, "u1", at=now)
    await add_pending(db, "u1", at=now)
    await db.commit()
    assert await tenant_immediate_per_hour(db, "default", 20) == 1
    assert await tenant_immediate_per_hour(db, "other", 20) == 5
    for tenant in ("missing", "bad-zero", "bad-neg", "bad-bool", "bad-str"):
        assert await tenant_immediate_per_hour(db, tenant, 20) == 20
    runtime = FakeRuntime({"u1": "u1@example.com"})
    assert runtime.settings.immediate_per_hour == 20
    claimed = await claim_batch(db, now)
    await db.commit()
    stats = await deliver_batch(runtime, db, claimed, now=now)
    assert (stats.sent, stats.demoted) == (1, 1)


async def test_write_many_fences_mixed_attempts_and_skips_reclaimed_and_finalized(db):
    """``write_many`` updates only still-owned pending rows across mixed attempt counts."""
    now = utcnow()
    d_keep_a1 = await add_pending(db, "u1", at=now)
    d_keep_a2 = await add_pending(db, "u2", at=now)
    d_reclaimed = await add_pending(db, "u3", at=now)
    d_finalized = await add_pending(db, "u4", at=now)
    d_keep_a1.attempts = 1
    d_keep_a2.attempts = 2
    d_reclaimed.attempts = 2  # claimed as 1, bumped to 2 by another worker
    d_finalized.attempts = 1
    d_finalized.status = "sent"
    await db.commit()
    claims = [
        Claim(r.id, attempts, r.user_id, r.notification_id, r.next_attempt_at)
        for r, attempts in (
            (d_keep_a1, 1),
            (d_keep_a2, 2),
            (d_reclaimed, 1),
            (d_finalized, 1),
        )
    ]
    changed = await write_many(db, claims, status="skipped", error_code="no_user")
    await db.commit()
    db.expire_all()
    assert changed == 2
    rows = await _rows_by_user(db)
    assert rows["u1"].status == "skipped" and rows["u1"].error_code == "no_user"
    assert rows["u2"].status == "skipped" and rows["u2"].error_code == "no_user"
    assert rows["u3"].status == "pending" and rows["u3"].attempts == 2
    assert rows["u4"].status == "sent"


async def test_stale_claim_cannot_overwrite_after_manual_retry(db, monkeypatch):
    """A delayed worker's old claim (same attempts=1) cannot overwrite a retried + reclaimed row."""
    from sm_notifications.delivery import dashboard as dashboard_mod
    from sm_notifications.delivery._triage import write_one

    monkeypatch.setattr(dashboard_mod, "kick_after_commit", lambda _db: None)
    t0 = utcnow()
    row = await add_pending(db, "u-fenced", at=t0)
    claimed_old = await claim_batch(db, t0)
    await db.commit()
    assert len(claimed_old) == 1
    stale_claim = Claim(
        claimed_old[0].id,
        claimed_old[0].attempts,
        claimed_old[0].user_id,
        claimed_old[0].notification_id,
        claimed_old[0].next_attempt_at,
    )
    assert stale_claim.attempts == 1

    # Row exhausts and fails, then admin retries it and a new worker reclaims it at attempts=1.
    row_db = await db.get(Delivery, row.id)
    assert row_db is not None
    row_db.status = "failed"
    row_db.attempts = 5
    await db.commit()

    await dashboard_mod.retry_delivery(db, row.id)
    db.expire_all()
    t1 = t0 + timedelta(minutes=1)
    claimed_new = await claim_batch(db, t1)
    await db.commit()
    assert len(claimed_new) == 1
    assert claimed_new[0].attempts == 1
    assert claimed_new[0].next_attempt_at != stale_claim.lease

    # Stale worker tries to mark the row sent using its old claim -> fenced out (0 rows).
    updated = await write_one(db, stale_claim, status="sent", error_code=None)
    assert updated is False
    db.expire_all()
    refreshed = await db.get(Delivery, stale_claim.id)
    assert refreshed is not None
    assert refreshed.status == "pending"
    assert refreshed.attempts == 1


async def test_terminal_failure_records_actual_failure_timestamp(db, monkeypatch):
    """Fifth-attempt transport failure stamps actual failure time, not claim lease expiry."""
    from sm_notifications.core import constants as c
    from sm_notifications.delivery import dashboard as dashboard_mod
    from sm_notifications.delivery import send as send_mod

    t_claim = utcnow().replace(microsecond=0)
    t_fail = t_claim + timedelta(seconds=3)
    d = await add_pending(db, "u-fail", at=t_claim)
    d.attempts = c.MAX_ATTEMPTS - 1
    await db.commit()

    monkeypatch.setattr(send_mod, "_wall", lambda: t_fail)

    async def fake_resolve(_db):
        return Boom()

    monkeypatch.setattr(send_mod, "resolve_mail_sender", fake_resolve)
    claimed = await claim_batch(db, t_claim)
    await db.commit()
    assert len(claimed) == 1
    assert claimed[0].next_attempt_at == t_claim + timedelta(minutes=c.CLAIM_LEASE_MINUTES)

    stats = await deliver_batch(FakeRuntime({"u-fail": "u@example.test"}), db, claimed, now=t_claim)
    assert stats.failed == 1
    dash = await dashboard_mod.delivery_dashboard(db)
    assert len(dash["recent_failures"]) == 1
    assert dash["recent_failures"][0]["id"] == str(d.id)
    assert dash["recent_failures"][0]["failed_at"] == t_fail.isoformat()


async def test_delayed_sweep_preserves_expired_lease_timestamp_and_ordering(db, monkeypatch):
    """An expired final lease keeps its lease-expiry failed_at, even if swept hours later."""
    from sm_notifications.core import constants as c
    from sm_notifications.delivery import dashboard as dashboard_mod
    from sm_notifications.delivery import send as send_mod

    t0 = utcnow().replace(microsecond=0)
    # Delivery 1: claimed on final attempt at t0 -> lease expires at t0 + 10m.
    d_expired = await add_pending(db, "u-exp", at=t0)
    d_expired.attempts = c.MAX_ATTEMPTS - 1
    await db.commit()
    claimed_exp = await claim_batch(db, t0)
    await db.commit()
    lease_deadline = t0 + timedelta(minutes=c.CLAIM_LEASE_MINUTES)
    assert claimed_exp[0].next_attempt_at == lease_deadline

    # Delivery 2: fails via transport 1 hour later (t0 + 60m), newer than d_expired's lease expiry.
    t_newer_claim = t0 + timedelta(hours=1)
    t_newer_fail = t_newer_claim + timedelta(seconds=2)
    d_newer = await add_pending(db, "u-new", at=t_newer_claim)
    d_newer.attempts = c.MAX_ATTEMPTS - 1
    await db.commit()
    monkeypatch.setattr(send_mod, "_wall", lambda: t_newer_fail)

    async def fake_resolve(_db):
        return Boom()

    monkeypatch.setattr(send_mod, "resolve_mail_sender", fake_resolve)
    claimed_new = await claim_batch(db, t_newer_claim)
    await db.commit()
    await deliver_batch(
        FakeRuntime({"u-new": "u@example.test"}), db, claimed_new, now=t_newer_claim
    )

    # Delayed sweep 4 hours later marks d_expired as failed without moving its failed_at to t0+4h.
    await claim_batch(db, t0 + timedelta(hours=4))
    await db.commit()

    dash = await dashboard_mod.delivery_dashboard(db)
    assert [f["id"] for f in dash["recent_failures"]] == [str(d_newer.id), str(d_expired.id)]
    assert dash["recent_failures"][0]["failed_at"] == t_newer_fail.isoformat()
    assert dash["recent_failures"][1]["failed_at"] == lease_deadline.isoformat()
