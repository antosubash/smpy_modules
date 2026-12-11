from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.mailer.mail import install_mail_sender
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.delivery import send
from sm_notifications.delivery.tick import deliver_due

from tests.delivery.support import FakeRuntime, delivery_statuses, seed_due


def _anchored_now():
    """Return a UTC timestamp aligned to minute 0 so tick rotation starts at index 0."""
    return utcnow().replace(minute=0, second=0, microsecond=0)


def _runtime_for(runtime):
    async def _get(db):
        return runtime

    return _get


async def _seed_users(sf, tenant, users, now):
    for user in users:
        await seed_due(sf, tenant, user, now)


def _install_timed_clock(monkeypatch, now, cost_for):
    clock = {"s": 0.0}
    monkeypatch.setattr(send, "_clock", lambda: clock["s"])
    monkeypatch.setattr(send, "_wall", lambda: now + timedelta(seconds=clock["s"]))

    class TimedSender:
        delivers_email = True

        async def send(self, message):
            clock["s"] += cost_for(message.to)

    install_mail_sender(TimedSender())


@pytest.mark.unbound_tenant
async def test_time_backlog_in_one_tenant_does_not_starve_later_tenant(sf, monkeypatch):
    """t1 has 10 slow rows (100 s each) and t2 has 1 row. Inside one BATCH_SECONDS (510 s)
    sweep, t1 stops after its fair share (255 s -> 3 sends), t2 gets served in the same
    sweep, and the leftover time (110 s) is redistributed back to t1 in round 2."""
    now = _anchored_now()
    t1_users = [f"a{i}" for i in range(10)]
    await _seed_users(sf, "t1", t1_users, now)
    await seed_due(sf, "t2", "b0", now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in [*t1_users, "b0"]})
    _install_timed_clock(monkeypatch, now, lambda _to: 100.0)
    try:
        stats = await deliver_due(sf, runtime_for=_runtime_for(runtime), now=now)
    finally:
        install_mail_sender(None)

    statuses = await delivery_statuses(sf)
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
    now = _anchored_now()
    t1_users = [f"a{i}" for i in range(10)]
    await _seed_users(sf, "t1", t1_users, now)
    await seed_due(sf, "t2", "b0", now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in [*t1_users, "b0"]})
    stats = await deliver_due(sf, runtime_for=_runtime_for(runtime), now=now, budget=6)
    statuses = await delivery_statuses(sf)
    assert stats.sent == 6
    assert statuses[("t2", "b0")] == ("sent", 1)
    assert sum(1 for u in t1_users if statuses[("t1", u)] == ("sent", 1)) == 5


@pytest.mark.unbound_tenant
async def test_single_active_tenant_uses_full_time_budget(sf, monkeypatch):
    """When only one tenant has due rows it receives the full BATCH_SECONDS budget."""
    now = _anchored_now()
    users = [f"a{i}" for i in range(7)]
    await _seed_users(sf, "t1", users, now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in users})
    _install_timed_clock(monkeypatch, now, lambda _to: 100.0)
    try:
        stats = await deliver_due(sf, runtime_for=_runtime_for(runtime), now=now)
    finally:
        install_mail_sender(None)

    assert stats.sent == 6
    assert stats.released == 1


@pytest.mark.unbound_tenant
async def test_unused_time_from_fast_tenant_is_redistributed(sf, monkeypatch):
    """t1 finishes in 1 s; t2 receives the remaining 509 s rather than being capped at 255 s."""
    now = _anchored_now()
    await seed_due(sf, "t1", "a0", now)
    t2_users = [f"b{i}" for i in range(6)]
    await _seed_users(sf, "t2", t2_users, now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in ["a0", *t2_users]})
    _install_timed_clock(monkeypatch, now, lambda to: 1.0 if to == "a0@example.com" else 100.0)
    try:
        stats = await deliver_due(sf, runtime_for=_runtime_for(runtime), now=now)
    finally:
        install_mail_sender(None)

    statuses = await delivery_statuses(sf)
    assert stats.sent == 7
    assert stats.released == 0
    assert all(status == ("sent", 1) for status in statuses.values())


@pytest.mark.unbound_tenant
async def test_failing_tenant_does_not_starve_later_tenant_or_spin(sf, captured_mail):
    """A lookup failure in t1 refunds t1's rows, does not retry t1 in the same sweep,
    and still delivers t2."""
    now = _anchored_now()
    await seed_due(sf, "t1", "a0", now)
    await seed_due(sf, "t2", "b0", now)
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
    stats = await deliver_due(sf, runtime_for=_runtime_for(runtime), now=now)
    assert t1_calls == 1
    assert stats.sent == 1 and stats.released == 1
    assert await delivery_statuses(sf) == {("t1", "a0"): ("pending", 0), ("t2", "b0"): ("sent", 1)}


@pytest.mark.unbound_tenant
async def test_rotation_serves_all_tenants_when_more_tenants_than_row_budget(sf, captured_mail):
    """With 3 continuously backlogged tenants and budget=2, consecutive 60 s ticks rotate
    the starting tenant so t3 is not starved at the end of the sort order."""
    base = _anchored_now()
    users: dict[str, str] = {}
    for tenant in ("t1", "t2", "t3"):
        for i in range(4):
            user = f"{tenant}_{i}"
            users[user] = f"{user}@example.com"
            await seed_due(sf, tenant, user, base)
    runtime = FakeRuntime(users)
    for step in range(3):
        await deliver_due(
            sf, runtime_for=_runtime_for(runtime), now=base + timedelta(seconds=60 * step), budget=2
        )

    statuses = await delivery_statuses(sf)
    sent_per_tenant = {
        tenant: sum(1 for (t, _), (st, _) in statuses.items() if t == tenant and st == "sent")
        for tenant in ("t1", "t2", "t3")
    }
    assert sent_per_tenant == {"t1": 2, "t2": 2, "t3": 2}


@pytest.mark.unbound_tenant
async def test_rotation_serves_all_tenants_under_tight_time_budget(sf, monkeypatch):
    """With 3 backlogged tenants and a time budget allowing 2 slow sends per sweep,
    consecutive ticks rotate so all 3 tenants make progress."""
    base = _anchored_now()
    users: dict[str, str] = {}
    for tenant in ("t1", "t2", "t3"):
        for i in range(3):
            user = f"{tenant}_{i}"
            users[user] = f"{user}@example.com"
            await seed_due(sf, tenant, user, base)
    runtime = FakeRuntime(users)
    for step in range(3):
        tick_now = base + timedelta(seconds=60 * step)
        _install_timed_clock(monkeypatch, tick_now, lambda _to: 25.0)
        try:
            await deliver_due(sf, runtime_for=_runtime_for(runtime), now=tick_now, time_budget=40.0)
        finally:
            install_mail_sender(None)

    statuses = await delivery_statuses(sf)
    sent_per_tenant = {
        tenant: sum(1 for (t, _), (st, _) in statuses.items() if t == tenant and st == "sent")
        for tenant in ("t1", "t2", "t3")
    }
    assert all(count >= 1 for count in sent_per_tenant.values())


@pytest.mark.unbound_tenant
async def test_slow_preparation_exceeding_slice_makes_progress_within_sweep_deadline(
    sf, monkeypatch
):
    """When every tenant's lookup exceeds its per-tenant slice (12 s > 10 s), the first
    send still runs while the sweep deadline permits it, no send starts at/after the
    sweep deadline, and rotated sweeps serve every tenant."""
    base = _anchored_now()
    users: dict[str, str] = {}
    for tenant in ("t1", "t2", "t3"):
        for i in range(2):
            user = f"{tenant}_{i}"
            users[user] = f"{user}@example.com"
            await seed_due(sf, tenant, user, base)
    runtime = FakeRuntime(users)
    orig_lookup = runtime.lookup
    send_starts: list[float] = []

    for step in range(2):
        tick_now = base + timedelta(seconds=60 * step)
        clock = {"s": 0.0}
        monkeypatch.setattr(send, "_clock", lambda c=clock: c["s"])
        monkeypatch.setattr(
            send, "_wall", lambda c=clock, n=tick_now: n + timedelta(seconds=c["s"])
        )

        async def slow_lookup(db, *, tenant_id, user_ids, c=clock):
            c["s"] += 12.0
            return await orig_lookup(db, tenant_id=tenant_id, user_ids=user_ids)

        runtime.lookup = slow_lookup

        class RecordingSender:
            delivers_email = True

            async def send(self, message, c=clock):
                send_starts.append(c["s"])
                c["s"] += 1.0

        install_mail_sender(RecordingSender())
        try:
            await deliver_due(sf, runtime_for=_runtime_for(runtime), now=tick_now, time_budget=30.0)
        finally:
            install_mail_sender(None)

    statuses = await delivery_statuses(sf)
    assert all(start < 30.0 for start in send_starts)
    for tenant in ("t1", "t2", "t3"):
        sent = sum(1 for (t, _), (st, _) in statuses.items() if t == tenant and st == "sent")
        assert sent >= 1, tenant
    for status, attempts in statuses.values():
        if status == "pending":
            assert attempts == 0


@pytest.mark.unbound_tenant
async def test_exact_slice_cutoff_releases_next_row(sf, monkeypatch):
    """When elapsed time lands exactly on the tenant slice (50.0 == 50.0), the next row
    is released with its attempt refunded rather than sent."""
    now = _anchored_now()
    await _seed_users(sf, "t1", ("a0", "a1", "a2"), now)
    await _seed_users(sf, "t2", ("b0", "b1"), now)
    runtime = FakeRuntime({u: f"{u}@example.com" for u in ("a0", "a1", "a2", "b0", "b1")})
    _install_timed_clock(monkeypatch, now, lambda _to: 25.0)
    try:
        stats = await deliver_due(sf, runtime_for=_runtime_for(runtime), now=now, time_budget=100.0)
    finally:
        install_mail_sender(None)

    statuses = await delivery_statuses(sf)
    t1_sent = sum(1 for i in range(3) if statuses[("t1", f"a{i}")] == ("sent", 1))
    t1_pending = sum(1 for i in range(3) if statuses[("t1", f"a{i}")] == ("pending", 0))
    assert t1_sent == 2 and t1_pending == 1
    assert stats.sent == 4 and stats.released == 1


@pytest.mark.unbound_tenant
async def test_sweep_deadline_exceeded_during_runtime_setup_claims_nothing(
    sf, monkeypatch, captured_mail
):
    """Time spent in runtime_for counts against the sweep deadline; if the deadline has
    already passed before claim_batch, nothing is claimed or sent."""
    now = _anchored_now()
    await seed_due(sf, "t1", "a0", now)
    runtime = FakeRuntime({"a0": "a0@example.com"})
    clock = {"s": 0.0}
    monkeypatch.setattr(send, "_clock", lambda: clock["s"])
    monkeypatch.setattr(send, "_wall", lambda: now + timedelta(seconds=clock["s"]))

    async def slow_runtime_for(db):
        clock["s"] += 15.0
        return runtime

    stats = await deliver_due(sf, runtime_for=slow_runtime_for, now=now, time_budget=10.0)
    assert stats.sent == 0 and stats.released == 0
    assert await delivery_statuses(sf) == {("t1", "a0"): ("pending", 0)}
    assert captured_mail.messages == []
