import asyncio

import pytest
from simple_module_core.runtime.leases import (
    InProcessLeaseBackend,
    configure_leases,
    reset_lease_backend,
)
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import get_app_services
from tests.support.web import URL, get, hello, session_user, streaming_request, web_app


async def test_revocation_during_lease_acquire_returns_403_and_releases_slots():
    inner = InProcessLeaseBackend()
    entered = asyncio.Event()
    resume = asyncio.Event()
    calls = 0

    class _PausingBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            nonlocal calls
            calls += 1
            if calls == 2:
                entered.set()
                await resume.wait()
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            return await inner.semaphore_release(name, token)

    configure_leases(_PausingBackend())
    try:
        cap_kwargs = {
            "cross_replica_caps": True,
            "max_streams_per_user": 1,
            "max_streams_per_tenant": 1,
            "max_streams_per_ip": 1,
        }
        url = f"{URL}?c=records"
        async with web_app(user=session_user(), **cap_kwargs) as app:
            register_channel(app, ChannelSpec("records"))
            pending = asyncio.create_task(get(app, url=url))
            await asyncio.wait_for(entered.wait(), 2)
            get_app_services(app).hub.revoke("u1", "revoked")
            resume.set()

            response = await asyncio.wait_for(pending, 2)
            assert response.status_code == 403
            assert response.json() == {"detail": "authorization_changed"}
            assert get_app_services(app).hub.count() == 0

            # All three slots were released and are immediately available again.
            configure_leases(inner)
            async with streaming_request(app, url=url) as (frames, _):
                assert hello((await asyncio.wait_for(frames.get(), 3))["body"])["granted"] == [
                    "records"
                ]
    finally:
        reset_lease_backend()


@pytest.mark.parametrize("exc_cls", [ConnectionError, TimeoutError])
@pytest.mark.parametrize("fail_position", [1, 2, 3])
async def test_backend_outage_during_acquire_returns_503_and_rolls_back(exc_cls, fail_position):
    inner = InProcessLeaseBackend()
    calls = 0

    class _OutageBackend(InProcessLeaseBackend):
        async def semaphore_acquire(self, name, token, slots, ttl):
            nonlocal calls
            calls += 1
            if calls == fail_position:
                raise exc_cls("lease backend unavailable")
            return await inner.semaphore_acquire(name, token, slots, ttl)

        async def semaphore_release(self, name, token):
            return await inner.semaphore_release(name, token)

    configure_leases(_OutageBackend())
    try:
        cap_kwargs = {
            "cross_replica_caps": True,
            "max_streams_per_user": 1,
            "max_streams_per_tenant": 1,
            "max_streams_per_ip": 1,
        }
        url = f"{URL}?c=records"
        async with web_app(user=session_user(), **cap_kwargs) as app:
            register_channel(app, ChannelSpec("records"))
            response = await get(app, url=url)
            assert response.status_code == 503
            assert response.json() == {"detail": "stream_limits_unavailable"}
            assert get_app_services(app).hub.count() == 0

            # Earlier acquired slots were rolled back cleanly.
            configure_leases(inner)
            async with streaming_request(app, url=url) as (frames, _):
                assert hello((await asyncio.wait_for(frames.get(), 3))["body"])["granted"] == [
                    "records"
                ]
    finally:
        reset_lease_backend()


async def test_stalled_send_closes_stream_before_min_heartbeat_lease_expires(monkeypatch):
    from fastapi import Request
    from sm_realtime.web.endpoints.views import realtime_stream

    lease_now = 0.0
    shared = InProcessLeaseBackend(clock=lambda: lease_now)
    configure_leases(shared)

    loop = asyncio.get_running_loop()
    real_clock = loop.time
    start = real_clock()
    now = start
    resumed_at = None

    def clock():
        return now if resumed_at is None else now + real_clock() - resumed_at

    monkeypatch.setattr(loop, "time", clock)

    try:
        cap_kwargs = {
            "cross_replica_caps": True,
            "heartbeat_seconds": 5,
            "max_streams_per_user": 1,
            "max_streams_per_tenant": 1,
            "max_streams_per_ip": 1,
        }
        url = f"{URL}?c=records"
        async with (
            web_app(user=session_user(), **cap_kwargs) as replica_a,
            web_app(user=session_user(), **cap_kwargs) as replica_b,
        ):
            register_channel(replica_a, ChannelSpec("records"))
            register_channel(replica_b, ChannelSpec("records"))

            stalled = asyncio.Event()

            async def stalled_send(message):
                if message["type"] == "http.response.body":
                    stalled.set()
                    await asyncio.Event().wait()

            async def receive():
                await asyncio.Event().wait()

            scope = {
                "type": "http",
                "asgi": {"spec_version": "2.4"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": URL,
                "raw_path": URL.encode(),
                "query_string": b"c=records",
                "headers": [],
                "client": ("127.0.0.1", 12345),
                "server": ("testserver", 80),
                "app": replica_a,
            }
            request = Request(scope, receive)
            request.state.user = session_user()
            request.state.tenant_id = "t1"
            request.state.resolved_permissions = set()
            response = await realtime_stream(request)

            serving = asyncio.create_task(response(scope, receive, stalled_send))
            try:
                for _ in range(20):
                    if stalled.is_set():
                        break
                    await asyncio.sleep(0)
                assert stalled.is_set()

                # At 5s (well before the 15s lease TTL), the stalled send times out and closes.
                now = start + 5.0
                lease_now = 5.0
                resumed_at = real_clock()
                await asyncio.wait_for(serving, timeout=1)
                assert get_app_services(replica_a).hub.count() == 0

                # Replica B can now acquire without any concurrent overlap.
                async with streaming_request(replica_b, url=url) as (frames_b, _):
                    assert hello((await asyncio.wait_for(frames_b.get(), 3))["body"])[
                        "granted"
                    ] == ["records"]
            finally:
                if not serving.done():
                    serving.cancel()
                    await asyncio.gather(serving, return_exceptions=True)
    finally:
        reset_lease_backend()


async def test_runtime_cross_replica_toggle_does_not_bypass_startup_mode():
    shared = InProcessLeaseBackend()
    configure_leases(shared)
    try:
        url = f"{URL}?c=records"
        async with web_app(
            user=session_user(), cross_replica_caps=True, max_streams_per_user=1
        ) as app:
            register_channel(app, ChannelSpec("records"))
            async with streaming_request(app, url=url) as (frames, _):
                hello((await asyncio.wait_for(frames.get(), 3))["body"])
                # Flipping the setting at runtime cannot bypass the snapshotted distributed cap.
                services = get_app_services(app)
                services.settings = services.settings.model_copy(
                    update={"cross_replica_caps": False}
                )
                assert (await get(app, url=url)).status_code == 429
    finally:
        reset_lease_backend()


async def test_missing_installation_identity_fails_closed_with_503():
    shared = InProcessLeaseBackend()
    configure_leases(shared)
    try:
        url = f"{URL}?c=records"
        async with web_app(
            user=session_user(),
            installation_id=None,
            cross_replica_caps=True,
            max_streams_per_user=1,
        ) as app:
            register_channel(app, ChannelSpec("records"))
            response = await get(app, url=url)
            assert response.status_code == 503
            assert response.json() == {"detail": "stream_limits_unavailable"}
            assert get_app_services(app).hub.count() == 0
    finally:
        reset_lease_backend()
