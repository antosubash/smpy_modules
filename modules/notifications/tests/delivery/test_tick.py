from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import all_tenants
from sm_notifications.core.tenancy import all_tenants as tagged
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.delivery.tick import deliver_due
from sm_notifications.models import Delivery
from sqlalchemy import select

from tests.delivery.support import FakeRuntime, add_pending


async def _seed(sf, tenant, user, now):
    with tenant_scope(tenant):
        async with sf() as db:
            await add_pending(db, user, at=now - timedelta(seconds=1))
            await db.commit()


async def _statuses(sf):
    with all_tenants():
        async with sf() as db:
            rows = (await db.execute(tagged(select(Delivery)))).scalars().all()
            return {(r.tenant_id, r.user_id): (r.status, r.attempts) for r in rows}


@pytest.mark.unbound_tenant
async def test_each_tenant_in_its_own_scope(sf, captured_mail):
    now = utcnow()
    await _seed(sf, "t1", "a", now)
    await _seed(sf, "t2", "b", now)
    runtime = FakeRuntime({"a": "a@example.com", "b": "b@example.com"})

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 2
    assert sorted(runtime.asked) == [("t1", {"a"}), ("t2", {"b"})]
    assert await _statuses(sf) == {("t1", "a"): ("sent", 1), ("t2", "b"): ("sent", 1)}


@pytest.mark.unbound_tenant
async def test_no_runtime_claims_nothing(sf, captured_mail):
    now = utcnow()
    await _seed(sf, "t1", "a", now)

    async def runtime_for(db):
        return None

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 0
    assert await _statuses(sf) == {("t1", "a"): ("pending", 0)}
    assert captured_mail.messages == []


@pytest.mark.unbound_tenant
async def test_budget_is_install_wide(sf, captured_mail):
    now = utcnow()
    for i in range(3):
        await _seed(sf, "t1", f"a{i}", now)
    await _seed(sf, "t2", "b", now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in ("a0", "a1", "a2", "b")})

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now, budget=2)
    assert stats.sent == 2
