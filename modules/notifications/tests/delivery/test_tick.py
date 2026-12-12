from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import all_tenants
from sm_notifications.core import constants
from sm_notifications.core.tenancy import all_tenants as tagged
from sm_notifications.delivery.tick import deliver_due
from sm_notifications.models import Delivery
from sqlalchemy import select

from tests.delivery.support import FakeRuntime, delivery_statuses, seed_due


@pytest.mark.unbound_tenant
async def test_each_tenant_in_its_own_scope(sf, captured_mail):
    now = utcnow()
    await seed_due(sf, "t1", "a", now)
    await seed_due(sf, "t2", "b", now)
    runtime = FakeRuntime({"a": "a@example.com", "b": "b@example.com"})

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 2
    assert sorted(runtime.asked) == [("t1", {"a"}), ("t2", {"b"})]
    assert await delivery_statuses(sf) == {("t1", "a"): ("sent", 1), ("t2", "b"): ("sent", 1)}


@pytest.mark.unbound_tenant
async def test_no_runtime_claims_nothing(sf, captured_mail):
    now = utcnow()
    await seed_due(sf, "t1", "a", now)

    async def runtime_for(db):
        return None

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 0
    assert await delivery_statuses(sf) == {("t1", "a"): ("pending", 0)}
    assert captured_mail.messages == []


@pytest.mark.unbound_tenant
async def test_budget_is_install_wide(sf, captured_mail):
    now = utcnow()
    for i in range(3):
        await seed_due(sf, "t1", f"a{i}", now)
    await seed_due(sf, "t2", "b", now)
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

    now = utcnow().replace(minute=0, second=0, microsecond=0)
    await seed_due(sf, "t1", "a", now)
    for user in ("b1", "b2", "b3"):
        await seed_due(sf, "t2", user, now)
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
    await seed_due(sf, "t1", "a", now)
    runtime = FakeRuntime({"a": "a@example.com"})

    async def broken_lookup(db, *, tenant_id, user_ids):
        raise RuntimeError("directory down for a@example.com")

    runtime.lookup = broken_lookup

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 0 and stats.released == 1
    assert await delivery_statuses(sf) == {("t1", "a"): ("pending", 0)}
    with all_tenants():
        async with sf() as db:
            row = (await db.execute(tagged(select(Delivery)))).scalars().one()
    assert row.next_attempt_at <= utcnow()  # due again, not leased
    assert "RuntimeError" in caplog.text and "a@example.com" not in caplog.text


@pytest.mark.unbound_tenant
async def test_exact_sweep_cutoff_during_lookup_releases_first_send(sf, monkeypatch, captured_mail):
    """When lookup finishes exactly at the sweep deadline (==), even the first send
    is skipped and its attempt is refunded."""
    from sm_notifications.delivery import send

    now = utcnow().replace(minute=0, second=0, microsecond=0)
    await seed_due(sf, "t1", "a", now)
    runtime = FakeRuntime({"a": "a@example.com"})
    orig_lookup = runtime.lookup
    clock = {"s": 0.0}
    monkeypatch.setattr(send, "_clock", lambda: clock["s"])
    monkeypatch.setattr(send, "_wall", lambda: now + timedelta(seconds=clock["s"]))

    async def lookup_hits_deadline(db, *, tenant_id, user_ids):
        clock["s"] = 10.0
        return await orig_lookup(db, tenant_id=tenant_id, user_ids=user_ids)

    runtime.lookup = lookup_hits_deadline

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now, time_budget=10.0)
    assert stats.sent == 0 and stats.released == 1
    assert await delivery_statuses(sf) == {("t1", "a"): ("pending", 0)}
    assert captured_mail.messages == []


@pytest.mark.unbound_tenant
async def test_hydrates_runtime_once_per_tick_across_tenants(sf, captured_mail):
    now = utcnow()
    await seed_due(sf, "t1", "a", now)
    await seed_due(sf, "t2", "b", now)
    calls = 0
    runtime = FakeRuntime({"a": "a@example.com", "b": "b@example.com"})

    async def runtime_for(db):
        nonlocal calls
        calls += 1
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 2
    assert calls == 1


@pytest.mark.unbound_tenant
async def test_tenant_cap_lookup_error_isolates_tenant_and_skips_when_email_disabled(
    sf, captured_mail, monkeypatch
):
    from sm_notifications.delivery import tick as tick_mod

    now = utcnow()
    await seed_due(sf, "t1", "a", now)
    await seed_due(sf, "t2", "b", now)
    runtime = FakeRuntime({"a": "a@example.com", "b": "b@example.com"})

    async def flaky_cap(_db, tenant, default):
        if tenant == "t1":
            raise RuntimeError("settings table boom")
        return default

    monkeypatch.setattr(tick_mod, "tenant_immediate_per_hour", flaky_cap)

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.sent == 1
    assert await delivery_statuses(sf) == {("t1", "a"): ("pending", 0), ("t2", "b"): ("sent", 1)}

    async def never_called(_db, _tenant, _default):
        raise AssertionError("should not look up tenant cap when email_enabled is False")

    monkeypatch.setattr(tick_mod, "tenant_immediate_per_hour", never_called)
    runtime.settings = runtime.settings.model_copy(update={"email_enabled": False})
    stats = await deliver_due(sf, runtime_for=runtime_for, now=now)
    assert stats.skipped == 1
    assert await delivery_statuses(sf) == {
        ("t1", "a"): ("skipped", 1),
        ("t2", "b"): ("sent", 1),
    }


@pytest.mark.unbound_tenant
async def test_slow_tenant_cap_lookup_past_deadline_skips_claim(sf, captured_mail, monkeypatch):
    from sm_notifications.delivery import send
    from sm_notifications.delivery import tick as tick_mod

    now = utcnow()
    await seed_due(sf, "t1", "a", now)
    clock = [0.0]
    monkeypatch.setattr(send, "_clock", lambda: clock[0])
    runtime = FakeRuntime({"a": "a@example.com"})

    async def slow_cap(_db, _tenant, default):
        clock[0] = 10.0  # exhausts sweep_deadline before claim_batch
        return default

    monkeypatch.setattr(tick_mod, "tenant_immediate_per_hour", slow_cap)

    async def runtime_for(db):
        return runtime

    stats = await deliver_due(sf, runtime_for=runtime_for, now=now, time_budget=10.0)
    assert stats.sent == 0 and stats.released == 0
    assert await delivery_statuses(sf) == {("t1", "a"): ("pending", 0)}
