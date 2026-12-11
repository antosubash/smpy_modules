from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.core.constants import DELIVERY_BATCH
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.models import Delivery
from sqlalchemy import select

from tests.delivery.support import add_pending
from tests.pg_support import USING_POSTGRES


async def test_claims_due_pending_and_bumps(db):
    now = utcnow()
    due = await add_pending(db, "u1", at=now - timedelta(seconds=1))
    await add_pending(db, "u2", at=now + timedelta(minutes=5))
    await add_pending(db, "u3", status="digest", at=now - timedelta(minutes=1))
    await db.commit()
    got = await claim_batch(db, now)
    await db.commit()
    assert [d.id for d in got] == [due.id]
    assert got[0].attempts == 1
    assert got[0].next_attempt_at > now


async def test_a_batch_is_at_most_the_default_limit(db):
    now = utcnow()
    for i in range(DELIVERY_BATCH + 1):
        await add_pending(db, f"u{i}", at=now - timedelta(seconds=1))
    await db.commit()
    assert len(await claim_batch(db, now)) == DELIVERY_BATCH


async def test_limit(db):
    now = utcnow()
    for i in range(3):
        await add_pending(db, f"u{i}", at=now - timedelta(seconds=1))
    await db.commit()
    assert len(await claim_batch(db, now, limit=2)) == 2


async def test_sequential_claims_never_repeat(db_state):
    now = utcnow()
    async with db_state.session_factory() as db:
        for i in range(4):
            await add_pending(db, f"u{i}", at=now - timedelta(seconds=1))
        await db.commit()
    async with db_state.session_factory() as one:
        first = await claim_batch(one, now, limit=2)
        await one.commit()
    async with db_state.session_factory() as two:
        second = await claim_batch(two, now)
        await two.commit()
    assert {d.id for d in first}.isdisjoint({d.id for d in second})
    assert len(first) + len(second) == 4


@pytest.mark.skipif(not USING_POSTGRES, reason="row locks need Postgres")
async def test_concurrent_claims_skip_locked(db_state):
    now = utcnow()
    async with db_state.session_factory() as db:
        for i in range(4):
            await add_pending(db, f"u{i}", at=now - timedelta(seconds=1))
        await db.commit()
    async with db_state.session_factory() as one, db_state.session_factory() as two:
        first = await claim_batch(one, now, limit=2)  # holds its row locks, uncommitted
        second = await claim_batch(two, now)
        await one.commit()
        await two.commit()
    assert {d.id for d in first}.isdisjoint({d.id for d in second})
    assert len(first) + len(second) == 4


async def test_exhausted_lease_becomes_failed(db):
    now = utcnow()
    row = await add_pending(db, "u1", at=now - timedelta(seconds=1), attempts=5)
    await db.commit()
    assert await claim_batch(db, now) == []
    await db.commit()
    got = (await db.execute(select(Delivery).where(Delivery.id == row.id))).scalar_one()
    await db.refresh(got)
    assert (got.status, got.error_code) == ("failed", "lease_expired")


@pytest.mark.unbound_tenant
async def test_the_lease_expiry_update_stays_in_its_tenant(db_state):
    from sm_notifications.core.tenancy import all_tenants, tenant_scope

    now = utcnow()
    for tenant in ("t1", "t2"):
        with tenant_scope(tenant):
            async with db_state.session_factory() as db:
                await add_pending(db, "u", at=now - timedelta(seconds=1), attempts=5)
                await db.commit()
    with tenant_scope("t1"):
        async with db_state.session_factory() as db:
            await claim_batch(db, now)
            await db.commit()
    from simple_module_db import all_tenants as unscoped

    with unscoped():
        async with db_state.session_factory() as db:
            rows = (await db.execute(all_tenants(select(Delivery)))).scalars().all()
            assert {r.tenant_id: r.status for r in rows} == {"t1": "failed", "t2": "pending"}
