import asyncio

import pytest
from simple_module_core.runtime.leases import InProcessLeaseBackend
from sm_realtime.core.settings import RealtimeSettings
from sm_realtime.hub.caps import CapBackendUnavailableError, StreamCaps, lease_ttl


class _FailBackend:
    async def acquire(self, name: str, token: str, ttl: float) -> int | None:
        raise AssertionError("lease backend should not be called")

    async def refresh(self, name: str, token: str, ttl: float) -> bool:
        raise AssertionError("lease backend should not be called")

    async def release(self, name: str, token: str) -> bool:
        raise AssertionError("lease backend should not be called")

    async def semaphore_acquire(self, name: str, token: str, slots: int, ttl: float) -> int | None:
        raise AssertionError("lease backend should not be called")

    async def semaphore_refresh(self, name: str, token: str, ttl: float) -> bool:
        raise AssertionError("lease backend should not be called")

    async def semaphore_release(self, name: str, token: str) -> bool:
        raise AssertionError("lease backend should not be called")


@pytest.mark.parametrize(
    ("limited_index", "limit", "capacity"),
    [
        (0, "user", 5),
        (1, "tenant", 500),
        (2, "ip", 20),
    ],
)
def test_caps_use_independent_keys_and_reject_atomically(limited_index, limit, capacity):
    caps = StreamCaps()
    settings = RealtimeSettings()
    assert getattr(settings, f"max_streams_per_{limit}") == capacity
    originals = [
        tuple("shared" if index == limited_index else str(i) for index in range(3))
        for i in range(capacity)
    ]
    for original in originals:
        assert caps.try_acquire(*original, settings) is None

    rejected = tuple("shared" if index == limited_index else "probe" for index in range(3))
    assert caps.try_acquire(*rejected, settings) == limit

    # At a limit of one, even one leaked count would block this acquisition.
    probe_settings = RealtimeSettings(
        max_streams_per_user=1, max_streams_per_tenant=1, max_streams_per_ip=1
    )
    probe = tuple("fresh" if index == limited_index else "probe" for index in range(3))
    assert caps.try_acquire(*probe, probe_settings) is None
    caps.release(*probe)

    caps.release(*originals[0])
    assert caps.try_acquire(*rejected, settings) is None
    caps.release(*rejected)
    assert caps.try_acquire(*originals[0], settings) is None


async def test_default_off_uses_in_process_counters_without_lease_backend():
    settings = RealtimeSettings(max_streams_per_user=1)
    assert settings.cross_replica_caps is False
    caps = StreamCaps(backend=_FailBackend())

    hold, limited = await caps.acquire("u1", "t1", "10.0.0.1", settings)
    assert limited is None
    assert hold is not None
    assert hold.distributed is False
    assert await hold.refresh() is True

    rejected, reason = await caps.acquire("u1", "t2", "10.0.0.2", settings)
    assert rejected is None
    assert reason == "user"

    await hold.release()
    await hold.release()  # idempotent
    assert await hold.refresh() is False

    reacquired, reason = await caps.acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None
    assert reacquired is not None
    await reacquired.release()


@pytest.mark.parametrize(
    ("limited_index", "limit"),
    [
        (0, "user"),
        (1, "tenant"),
        (2, "ip"),
    ],
)
async def test_cross_replica_caps_enforced_across_instances(limited_index, limit):
    shared = InProcessLeaseBackend()
    replica_a = StreamCaps(backend=shared)
    replica_b = StreamCaps(backend=shared)
    settings = RealtimeSettings(
        cross_replica_caps=True,
        max_streams_per_user=2,
        max_streams_per_tenant=2,
        max_streams_per_ip=2,
    )

    first = tuple("shared" if idx == limited_index else f"a{idx}" for idx in range(3))
    second = tuple("shared" if idx == limited_index else f"b{idx}" for idx in range(3))
    third = tuple("shared" if idx == limited_index else f"c{idx}" for idx in range(3))

    hold_a, reason_a = await replica_a.acquire(*first, settings)
    hold_b, reason_b = await replica_b.acquire(*second, settings)
    assert reason_a is None and hold_a is not None and hold_a.distributed is True
    assert reason_b is None and hold_b is not None and hold_b.distributed is True

    denied, reason = await replica_b.acquire(*third, settings)
    assert denied is None
    assert reason == limit

    # Earlier slots acquired before rejection must have been rolled back.
    probe_settings = RealtimeSettings(
        cross_replica_caps=True,
        max_streams_per_user=1,
        max_streams_per_tenant=1,
        max_streams_per_ip=1,
    )
    probe = tuple("fresh" if idx == limited_index else f"c{idx}" for idx in range(3))
    probe_hold, probe_reason = await replica_a.acquire(*probe, probe_settings)
    assert probe_reason is None and probe_hold is not None
    await probe_hold.release()

    await hold_a.release()
    hold_c, reason_c = await replica_b.acquire(*third, settings)
    assert reason_c is None and hold_c is not None
    await hold_b.release()
    await hold_c.release()


@pytest.mark.parametrize(
    ("exc_type", "expected_exc"),
    [
        (RuntimeError, CapBackendUnavailableError),
        (asyncio.CancelledError, asyncio.CancelledError),
    ],
)
async def test_cross_replica_acquire_exception_rolls_back_earlier_slots(exc_type, expected_exc):
    inner = InProcessLeaseBackend()
    calls = 0

    class _ExplodingBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise exc_type("boom")
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_ExplodingBackend())
    settings = RealtimeSettings(
        cross_replica_caps=True,
        max_streams_per_user=1,
        max_streams_per_tenant=1,
        max_streams_per_ip=1,
    )

    with pytest.raises(expected_exc):
        await caps.acquire("u1", "t1", "10.0.0.1", settings)

    # User slot acquired before the 2nd call blew up must be free again.
    clean = StreamCaps(backend=inner)
    hold, reason = await clean.acquire("u1", "t2", "10.0.0.2", settings)
    assert reason is None and hold is not None
    await hold.release()


async def test_cross_replica_heartbeat_refresh_extends_ttl_and_detects_loss():
    now = 100.0
    shared = InProcessLeaseBackend(clock=lambda: now)
    replica_a = StreamCaps(backend=shared)
    replica_b = StreamCaps(backend=shared)
    settings = RealtimeSettings(
        cross_replica_caps=True,
        heartbeat_seconds=10,
        max_streams_per_user=1,
    )
    assert lease_ttl(settings.heartbeat_seconds) == 30.0

    hold, reason = await replica_a.acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and hold is not None

    # Refresh at 15s extends expiry to 145s (past initial 130s).
    now = 115.0
    assert await hold.refresh() is True

    now = 140.0
    denied, denied_reason = await replica_b.acquire("u1", "t2", "10.0.0.2", settings)
    assert denied is None and denied_reason == "user"

    # Without refresh past 145s, the lease expires and refresh reports False.
    now = 146.0
    assert await hold.refresh() is False
    hold_b, reason_b = await replica_b.acquire("u1", "t2", "10.0.0.2", settings)
    assert reason_b is None and hold_b is not None
    await hold.release()
    await hold_b.release()


async def test_cross_replica_refresh_and_release_handle_backend_errors():
    inner = InProcessLeaseBackend()
    fail_refresh = False
    fail_first_release = False
    release_calls = 0

    class _FlakyBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_refresh(self, name, token, ttl):
            if fail_refresh:
                raise ConnectionError("redis down")
            return await inner.semaphore_refresh(name, token, ttl)

        async def semaphore_release(self, name, token):
            nonlocal release_calls
            release_calls += 1
            if fail_first_release and release_calls == 1:
                raise ConnectionError("redis down")
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_FlakyBackend())
    settings = RealtimeSettings(
        cross_replica_caps=True,
        max_streams_per_user=1,
        max_streams_per_tenant=1,
        max_streams_per_ip=1,
    )
    hold, reason = await caps.acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and hold is not None

    fail_refresh = True
    assert await hold.refresh() is False

    fail_first_release = True
    await hold.release()
    await hold.release()  # idempotent
    assert release_calls == 3

    # The remaining two leases (user + tenant) were still released despite the first error.
    clean = StreamCaps(backend=inner)
    reacquired, reason = await clean.acquire("u1", "t1", "10.0.0.2", settings)
    assert reason is None and reacquired is not None
    await reacquired.release()
