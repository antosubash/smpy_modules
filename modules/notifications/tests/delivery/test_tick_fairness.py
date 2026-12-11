from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.mailer.mail import install_mail_sender
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import all_tenants
from sm_notifications.core.tenancy import all_tenants as tagged
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.delivery import send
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


def _install_timed_clock(monkeypatch, now, cost_for):
    clock = {"s": 0.0}
    monkeypatch.setattr(send, "_clock", lambda: clock["s"])
    monkeypatch.setattr(send, "_wall", lambda: now + timedelta(seconds=clock["s"]))

    class TimedSender:
        delivers_email = True

        async def send(self, message):
            clock["s"] += cost_for(message.to)

    install_mail_sender(TimedSender())
    return clock


@pytest.mark.unbound_tenant
async def test_time_backlog_in_one_tenant_does_not_starve_later_tenant(sf, monkeypatch):
    """t1 has 10 slow rows (100 s each) and t2 has 1 row. Inside one BATCH_SECONDS (510 s)
    sweep, t1 stops after its fair share (255 s -> 3 sends), t2 gets served in the same
    sweep, and the leftover time (110 s) is redistributed back to t1 in round 2."""
    now = utcnow()
    t1_users = [f"a{i}" for i in range(10)]
    for u in t1_users:
        await _seed(sf, "t1", u, now)
    await _seed(sf, "t2", "b0", now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in [*t1_users, "b0"]})

    async def runtime_for(db):
        return runtime

    _install_timed_clock(monkeypatch, now, lambda _to: 100.0)
    try:
        stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    finally:
        install_mail_sender(None)

    statuses = await _statuses(sf)
    assert statuses[("t2", "b0")] == ("sent", 1)
    t1_sent = [u for u in t1_users if statuses[("t1", u)][0] == "sent"]
    t1_pending = [u for u in t1_users if statuses[("t1", u)] == ("pending", 0)]
    assert len(t1_sent) == 5
    assert len(t1_pending) == 5
    assert stats.sent == 6


@pytest.mark.unbound_tenant
async def test_row_backlog_in_one_tenant_does_not_starve_later_tenant(sf, captured_mail):
    """With a 6-row install budget, t1 (10 rows) and t2 (1 row) split round 1, t2 is served,
    and t1 receives the leftover budget in round 2 so no throughput is wasted."""
    now = utcnow()
    t1_users = [f"a{i}" for i in range(10)]
    for u in t1_users:
        await _seed(sf, "t1", u, now)
    await _seed(sf, "t2", "b0", now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in [*t1_users, "b0"]})

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now, budget=6)
    statuses = await _statuses(sf)
    assert stats.sent == 6
    assert statuses[("t2", "b0")] == ("sent", 1)
    assert sum(1 for u in t1_users if statuses[("t1", u)] == ("sent", 1)) == 5


@pytest.mark.unbound_tenant
async def test_single_active_tenant_uses_full_time_budget(sf, monkeypatch):
    """When only one tenant has due rows it receives the full BATCH_SECONDS budget."""
    now = utcnow()
    users = [f"a{i}" for i in range(7)]
    for u in users:
        await _seed(sf, "t1", u, now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in users})

    async def runtime_for(db):
        return runtime

    _install_timed_clock(monkeypatch, now, lambda _to: 100.0)
    try:
        stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    finally:
        install_mail_sender(None)

    assert stats.sent == 6
    assert stats.released == 1


@pytest.mark.unbound_tenant
async def test_unused_time_from_fast_tenant_is_redistributed(sf, monkeypatch):
    """t1 finishes in 1 s; t2 receives the remaining 509 s rather than being capped at 255 s."""
    now = utcnow()
    await _seed(sf, "t1", "a0", now)
    t2_users = [f"b{i}" for i in range(6)]
    for u in t2_users:
        await _seed(sf, "t2", u, now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in ["a0", *t2_users]})

    async def runtime_for(db):
        return runtime

    _install_timed_clock(monkeypatch, now, lambda to: 1.0 if to == "a0@example.com" else 100.0)
    try:
        stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    finally:
        install_mail_sender(None)

    statuses = await _statuses(sf)
    assert stats.sent == 7
    assert stats.released == 0
    assert all(status == ("sent", 1) for status in statuses.values())


@pytest.mark.unbound_tenant
async def test_failing_tenant_does_not_starve_later_tenant_or_spin(sf, captured_mail):
    """A lookup failure in t1 refunds t1's rows, does not retry t1 in the same sweep,
    and still delivers t2."""
    now = utcnow()
    await _seed(sf, "t1", "a0", now)
    await _seed(sf, "t2", "b0", now)
    runtime = FakeRuntime({"a0": "a0@example.com", "b0": "b0@example.com"})
    orig_lookup = runtime.lookup
    t1_calls = 0

    async def failing_for_t1(db, *, tenant_id, user_ids):
        nonlocal t1_calls
        if tenant_id == "t1":
            t1_calls += 1
            raise RuntimeError("directory down")
        return await orig_lookup(db, tenant_id=tenant_id, user_ids=user_ids)

    runtime.lookup = failing_for_t1

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert t1_calls == 1
    assert stats.sent == 1 and stats.released == 1
    assert await _statuses(sf) == {("t1", "a0"): ("pending", 0), ("t2", "b0"): ("sent", 1)}
