import asyncio
from contextlib import suppress

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError as RedisResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError
from simple_module_core.runtime.leases import InProcessLeaseBackend
from sm_realtime.core.settings import RealtimeSettings
from sm_realtime.hub.caps import CapBackendUnavailableError, StreamCaps


def _strict_settings(**overrides) -> RealtimeSettings:
    defaults = {
        "cross_replica_caps": True,
        "max_streams_per_user": 1,
        "max_streams_per_tenant": 1,
        "max_streams_per_ip": 1,
    }
    defaults.update(overrides)
    return RealtimeSettings(**defaults)


@pytest.mark.parametrize("exc_cls", [RedisConnectionError, RedisTimeoutError])
@pytest.mark.parametrize("fail_position", [1, 2, 3])
async def test_refresh_handles_redis_exceptions_at_every_position(exc_cls, fail_position):
    inner = InProcessLeaseBackend()
    refresh_calls = 0

    class _RedisFailingRefresh(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_refresh(self, name, token, ttl):
            nonlocal refresh_calls
            refresh_calls += 1
            if refresh_calls == fail_position:
                raise exc_cls("redis refresh failed")
            return await inner.semaphore_refresh(name, token, ttl)

        async def semaphore_release(self, name, token):
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_RedisFailingRefresh())
    settings = _strict_settings()
    hold, reason = await caps.acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and hold is not None

    assert await hold.refresh() is False
    await hold.release()

    # All three slots (including any refreshed before the failure) are released.
    reacquired, reason = await StreamCaps(backend=inner).acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and reacquired is not None
    await reacquired.release()


async def test_release_completes_all_slots_when_caller_is_cancelled():
    inner = InProcessLeaseBackend()
    first_release_entered = asyncio.Event()
    unblock_first_release = asyncio.Event()
    release_calls = 0

    class _SlowReleaseBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            nonlocal release_calls
            release_calls += 1
            if release_calls == 1:
                first_release_entered.set()
                await unblock_first_release.wait()
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_SlowReleaseBackend())
    settings = _strict_settings()
    hold, reason = await caps.acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and hold is not None

    task = asyncio.create_task(hold.release())
    await asyncio.wait_for(first_release_entered.wait(), 1)
    task.cancel()
    await asyncio.sleep(0)
    unblock_first_release.set()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)

    assert release_calls == 3
    reacquired, reason = await StreamCaps(backend=inner).acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and reacquired is not None
    await reacquired.release()


@pytest.mark.parametrize("release_exc", [RedisResponseError("ERR"), RuntimeError("db error")])
async def test_unexpected_release_errors_still_release_remaining_slots_and_preserve_error(
    release_exc,
):
    inner = InProcessLeaseBackend()
    release_calls = 0

    class _BadReleaseBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            if name.endswith(":ip:10.0.0.1"):
                raise ConnectionError("backend down")
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            nonlocal release_calls
            release_calls += 1
            if release_calls == 1:
                raise release_exc
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_BadReleaseBackend())
    settings = _strict_settings()

    with pytest.raises(CapBackendUnavailableError):
        await caps.acquire("u1", "t1", "10.0.0.1", settings)

    # First release (in-flight ip) failed; remaining releases (tenant + user) still ran.
    assert release_calls == 3
    clean = StreamCaps(backend=inner)
    hold, reason = await clean.acquire("u1", "t1", "10.0.0.2", settings)
    assert reason is None and hold is not None
    await hold.release()


async def test_installation_namespace_isolates_independent_installations():
    shared = InProcessLeaseBackend()
    install_a_replica_1 = StreamCaps(backend=shared, namespace="inst-a")
    install_a_replica_2 = StreamCaps(backend=shared, namespace="inst-a")
    install_b = StreamCaps(backend=shared, namespace="inst-b")
    settings = _strict_settings()

    hold_a, reason_a = await install_a_replica_1.acquire("u1", "default", "10.0.0.1", settings)
    assert reason_a is None and hold_a is not None

    # Same installation on another replica contends.
    denied, reason_denied = await install_a_replica_2.acquire("u1", "default", "10.0.0.1", settings)
    assert denied is None and reason_denied == "user"

    # Separate installation sharing the same backend does not contend.
    hold_b, reason_b = await install_b.acquire("u1", "default", "10.0.0.1", settings)
    assert reason_b is None and hold_b is not None

    await hold_a.release()
    await hold_b.release()


async def test_configured_mode_snapshot_ignores_runtime_setting_toggle():
    shared = InProcessLeaseBackend()
    caps = StreamCaps(backend=shared)
    caps.configure(cross_replica=True, namespace="inst-1")

    hold, reason = await caps.acquire("u1", "t1", "10.0.0.1", _strict_settings())
    assert reason is None and hold is not None

    # Toggling settings.cross_replica_caps to False at runtime cannot admit a second stream.
    denied, denied_reason = await caps.acquire(
        "u1", "t2", "10.0.0.2", _strict_settings(cross_replica_caps=False)
    )
    assert denied is None and denied_reason == "user"
    await hold.release()

    # Reverse direction: configured False ignores runtime True.
    local_caps = StreamCaps(backend=shared)
    local_caps.configure(cross_replica=False, namespace="inst-1")
    local_hold, local_reason = await local_caps.acquire(
        "u1", "t1", "10.0.0.1", _strict_settings(cross_replica_caps=False)
    )
    assert local_reason is None and local_hold is not None and local_hold.distributed is False
    denied_local, denied_local_reason = await local_caps.acquire(
        "u1", "t2", "10.0.0.2", _strict_settings(cross_replica_caps=True)
    )
    assert denied_local is None and denied_local_reason == "user"
    with suppress(Exception):
        await local_hold.release()


async def test_slow_acquire_exceeding_budget_rolls_back_and_raises():
    now = 0.0
    inner = InProcessLeaseBackend(clock=lambda: now)
    calls = 0

    class _SlowBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            nonlocal now, calls
            calls += 1
            if calls == 2:
                now += 6.0  # exceeds heartbeat_seconds=5 budget
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_SlowBackend(), clock=lambda: now)
    settings = _strict_settings(heartbeat_seconds=5)
    with pytest.raises(CapBackendUnavailableError):
        await caps.acquire("u1", "t1", "10.0.0.1", settings)

    # All slots acquired before timeout were rolled back cleanly.
    reacquired, reason = await StreamCaps(backend=inner, clock=lambda: now).acquire(
        "u1", "t1", "10.0.0.1", settings
    )
    assert reason is None and reacquired is not None
    await reacquired.release()


async def test_cancellation_after_backend_reserves_slot_releases_in_flight_lease():
    inner = InProcessLeaseBackend()
    calls = 0

    class _CancelAfterReserveBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            nonlocal calls
            calls += 1
            fence = await inner.semaphore_acquire(name, token, slots, ttl)
            if calls == 2:
                raise asyncio.CancelledError
            return fence

        async def semaphore_release(self, name, token):
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_CancelAfterReserveBackend())
    settings = _strict_settings()
    with pytest.raises(asyncio.CancelledError):
        await caps.acquire("u1", "t1", "10.0.0.1", settings)

    # Both the 1st slot AND the 2nd in-flight reserved slot were released.
    reacquired, reason = await StreamCaps(backend=inner).acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and reacquired is not None
    await reacquired.release()


async def test_cancellation_during_contention_rollback_releases_each_slot_once():
    inner = InProcessLeaseBackend()
    rollback_entered = asyncio.Event()
    unblock_rollback = asyncio.Event()
    release_calls = 0

    class _SlowRollbackBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            nonlocal release_calls
            release_calls += 1
            if release_calls == 1:
                rollback_entered.set()
                await unblock_rollback.wait()
            return await inner.semaphore_release(name, token)

    settings = _strict_settings()
    # Occupy tenant slot t1 so the second acquire contends on tenant after acquiring user u2.
    blocker, reason = await StreamCaps(backend=inner).acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and blocker is not None

    caps = StreamCaps(backend=_SlowRollbackBackend())
    task = asyncio.create_task(caps.acquire("u2", "t1", "10.0.0.2", settings))
    await asyncio.wait_for(rollback_entered.wait(), 1)
    task.cancel()
    await asyncio.sleep(0)
    unblock_rollback.set()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)

    assert release_calls == 1
    await blocker.release()


async def test_stalled_release_still_releases_other_slots_concurrently(monkeypatch):
    from sm_realtime.hub import caps as caps_module

    monkeypatch.setattr(caps_module, "RELEASE_TIMEOUT_SECONDS", 0.05)
    inner = InProcessLeaseBackend()

    class _StallingIpReleaseBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            if name.endswith(":ip:10.0.0.1"):
                await asyncio.Event().wait()
            return await inner.semaphore_release(name, token)

    caps = StreamCaps(backend=_StallingIpReleaseBackend())
    settings = _strict_settings()
    hold, reason = await caps.acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and hold is not None

    await hold.release()
    # User and tenant slots were released concurrently despite the stalled IP release.
    reacquired, reason = await StreamCaps(backend=inner).acquire("u1", "t1", "10.0.0.2", settings)
    assert reason is None and reacquired is not None
    await reacquired.release()
