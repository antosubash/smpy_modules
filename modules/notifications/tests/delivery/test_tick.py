from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import all_tenants
from sm_notifications.core import constants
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


@pytest.mark.unbound_tenant
async def test_a_later_tenant_never_sends_past_its_own_lease(sf, monkeypatch):
    """Each send takes 300 s. t2 is claimed 300 s into the tick: its lease runs from
    then, it gets the remaining sweep time budget (210 s), and no send ends past its lease."""
    from simple_module_core.mailer.mail import install_mail_sender
    from sm_notifications.delivery import claim as claim_mod
    from sm_notifications.delivery import send, tick

    now = utcnow()
    await _seed(sf, "t1", "a", now)
    for user in ("b1", "b2", "b3"):
        await _seed(sf, "t2", user, now)
    clock = {"s": 0.0}
    monkeypatch.setattr(send, "_clock", lambda: clock["s"])
    monkeypatch.setattr(send, "_wall", lambda: now + timedelta(seconds=clock["s"]))

    class Slow:
        delivers_email = True

        async def send(self, message):
            clock["s"] += 300

    leases: dict[str, object] = {}
    real_claim = claim_mod.claim_batch

    async def recording_claim(db, at, limit=constants.DELIVERY_BATCH):
        rows = await real_claim(db, at, limit=limit)
        leases.update({r.user_id: r.next_attempt_at for r in rows})
        return rows

    monkeypatch.setattr(tick, "claim_batch", recording_claim)
    install_mail_sender(Slow())
    try:
        runtime = FakeRuntime({u: f"{u}@example.com" for u in ("a", "b1", "b2", "b3")})

        async def runtime_for(db):
            return runtime

        stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    finally:
        install_mail_sender(None)
    with all_tenants():
        async with sf() as db:
            rows = (await db.execute(tagged(select(Delivery)))).scalars().all()
    sent = {r.user_id: r.sent_at for r in rows if r.status == "sent"}
    assert "a" in sent and len(sent) == 2 and stats.released == 2  # t2: one sent, two back
    assert all(leases[u] == now + timedelta(seconds=300 + 600) for u in ("b1", "b2", "b3"))
    for user, at in sent.items():
        assert at <= leases[user], user


@pytest.mark.unbound_tenant
async def test_a_lookup_failure_refunds_the_claimed_attempts(sf, captured_mail, caplog):
    now = utcnow()
    await _seed(sf, "t1", "a", now)
    runtime = FakeRuntime({"a": "a@example.com"})

    async def broken_lookup(db, *, tenant_id, user_ids):
        raise RuntimeError("directory down for a@example.com")

    runtime.lookup = broken_lookup

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 0 and stats.released == 1
    assert await _statuses(sf) == {("t1", "a"): ("pending", 0)}
    with all_tenants():
        async with sf() as db:
            row = (await db.execute(tagged(select(Delivery)))).scalars().one()
    assert row.next_attempt_at <= utcnow()  # due again, not leased
    assert "RuntimeError" in caplog.text and "a@example.com" not in caplog.text
