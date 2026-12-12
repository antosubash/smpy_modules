from __future__ import annotations

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db.queries.stored_settings import SCOPE_TENANT, Setting
from sm_notifications.core.settings import tenant_immediate_per_hour
from sm_notifications.delivery._triage import Claim, write_many
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery
from sqlalchemy import select

from .support import FakeRuntime, add_pending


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
        Claim(d_keep_a1.id, 1, d_keep_a1.user_id, d_keep_a1.notification_id),
        Claim(d_keep_a2.id, 2, d_keep_a2.user_id, d_keep_a2.notification_id),
        Claim(d_reclaimed.id, 1, d_reclaimed.user_id, d_reclaimed.notification_id),
        Claim(d_finalized.id, 1, d_finalized.user_id, d_finalized.notification_id),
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
