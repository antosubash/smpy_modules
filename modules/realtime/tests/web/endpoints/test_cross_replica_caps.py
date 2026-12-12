import asyncio
from types import SimpleNamespace

import pytest
from simple_module_core.runtime.leases import (
    InProcessLeaseBackend,
    configure_leases,
    reset_lease_backend,
)
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import get_app_services
from sm_realtime.web import sse as sse_module
from tests.support.web import (
    URL,
    ManualTimer,
    get,
    hello,
    session_user,
    streaming_request,
    web_app,
)


def _user(user_id: str):
    return SimpleNamespace(id=user_id, auth_kind="session", roles=())


@pytest.mark.parametrize("limit", ["user", "tenant", "ip"])
async def test_cross_replica_429_and_release_across_two_apps(limit):
    shared = InProcessLeaseBackend()
    configure_leases(shared)
    try:
        cap_kwargs = {"cross_replica_caps": True, f"max_streams_per_{limit}": 1}
        user_a = _user("u1")
        user_b = _user("u1" if limit == "user" else "u2")
        tenant_b = "t1" if limit == "tenant" else "t2"
        ip_b = "127.0.0.1" if limit == "ip" else "127.0.0.2"
        url = f"{URL}?c=records"

        async with (
            web_app(user=user_a, tenant="t1", **cap_kwargs) as replica_a,
            web_app(user=user_b, tenant=tenant_b, **cap_kwargs) as replica_b,
        ):
            register_channel(replica_a, ChannelSpec("records"))
            register_channel(replica_b, ChannelSpec("records"))

            async with streaming_request(replica_a, url=url) as (frames_a, _):
                hello((await asyncio.wait_for(frames_a.get(), 3))["body"])

                rejected = await get(replica_b, url=url, ip=ip_b)
                assert rejected.status_code == 429
                assert rejected.json() == {"detail": "stream_limit_reached"}
                assert rejected.headers["retry-after"] == "30"

            # Closing the stream on replica A releases the shared lease for replica B.
            async with streaming_request(replica_b, url=url) as (frames_b, _):
                assert hello((await asyncio.wait_for(frames_b.get(), 3))["body"])["granted"] == [
                    "records"
                ]
    finally:
        reset_lease_backend()


async def test_default_off_allows_independent_per_replica_caps():
    shared = InProcessLeaseBackend()
    configure_leases(shared)
    try:
        url = f"{URL}?c=records"
        async with (
            web_app(user=session_user(), max_streams_per_user=1) as replica_a,
            web_app(user=session_user(), max_streams_per_user=1) as replica_b,
        ):
            register_channel(replica_a, ChannelSpec("records"))
            register_channel(replica_b, ChannelSpec("records"))

            async with (
                streaming_request(replica_a, url=url) as (frames_a, _),
                streaming_request(replica_b, url=url) as (frames_b, _),
            ):
                hello((await asyncio.wait_for(frames_a.get(), 3))["body"])
                hello((await asyncio.wait_for(frames_b.get(), 3))["body"])
                assert (await get(replica_a, url=url)).status_code == 429
                assert (await get(replica_b, url=url)).status_code == 429
    finally:
        reset_lease_backend()


async def test_heartbeat_refresh_and_lease_loss_closes_stream_and_releases_slots(monkeypatch):
    lease_now = 100.0
    timer = ManualTimer()
    shared = InProcessLeaseBackend(clock=lambda: lease_now)
    configure_leases(shared)

    orig_stream_events = sse_module.stream_events

    def patched_stream_events(*args, **kwargs):
        kwargs.setdefault("clock", timer.clock)
        kwargs.setdefault("timer", timer.wait)
        if kwargs.get("lease_started_at") is not None:
            kwargs["lease_started_at"] = timer.clock()
        return orig_stream_events(*args, **kwargs)

    from sm_realtime.web.endpoints import views as views_module

    monkeypatch.setattr(views_module, "stream_events", patched_stream_events)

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

            async with streaming_request(replica_a, url=url) as (frames_a, response_a):
                hello((await asyncio.wait_for(frames_a.get(), 3))["body"])

                # Advance 10s (still within 15s TTL) and trigger heartbeat: refreshes lease.
                lease_now += 10.0
                await timer.advance(5)
                ping = await asyncio.wait_for(frames_a.get(), 3)
                assert ping["body"] == b": ping\n\n"

                # Advance 10s more (20s since start > initial 15s TTL, but refreshed at 110s).
                lease_now += 10.0
                assert (await get(replica_b, url=url)).status_code == 429

                # Expire the lease completely and trigger the next heartbeat.
                lease_now += 30.0
                await timer.advance(5)
                bye = await asyncio.wait_for(frames_a.get(), 3)
                assert bye["body"] == b'event: bye\ndata: {"reason":"lease_lost"}\n\n'
                await asyncio.wait_for(response_a, 3)

            assert get_app_services(replica_a).hub.count() == 0
            # Replica B can now acquire immediately.
            async with streaming_request(replica_b, url=url) as (frames_b, _):
                assert hello((await asyncio.wait_for(frames_b.get(), 3))["body"])["granted"] == [
                    "records"
                ]
    finally:
        reset_lease_backend()


async def test_expired_lease_delivers_bye_with_synchronized_clock():
    from sm_realtime.core.settings import RealtimeSettings
    from sm_realtime.hub.caps import StreamCaps
    from sm_realtime.hub.hub import RealtimeHub
    from sm_realtime.web.endpoints.views import _StreamResponse
    from sm_realtime.web.sse import stream_events

    now = 0.0
    clock = lambda: now  # noqa: E731
    backend = InProcessLeaseBackend(clock=clock)
    caps = StreamCaps(backend=backend, namespace="inst-1", clock=clock)
    settings = RealtimeSettings(
        cross_replica_caps=True, heartbeat_seconds=5, max_streams_per_user=1
    )
    hold, reason = await caps.acquire("u1", "t1", "10.0.0.1", settings)
    assert reason is None and hold is not None

    stream = RealtimeHub().open_stream("u1", "t1", set())
    events = stream_events(
        stream,
        heartbeat=5,
        max_age=60,
        reconnected=False,
        granted=[],
        denied=[],
        clock=clock,
        on_heartbeat=hold.refresh,
        lease_started_at=hold.acquired_at,
    )
    bodies: list[bytes] = []

    async def send(msg):
        nonlocal now
        if msg["type"] == "http.response.body":
            bodies.append(msg.get("body", b""))
            if msg.get("body", b"").startswith(b"event: hello\n"):
                now = 16.0  # expire the 15s lease

    async def receive():
        await asyncio.Event().wait()

    response = _StreamResponse(
        events,
        hold.release,
        send_timeout=lambda: min(5.0, hold.remaining_ttl() or 0.0),
    )
    await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
    assert any(b'event: bye\ndata: {"reason":"lease_lost"}\n\n' in b for b in bodies)
    assert bodies[-1] == b""


async def test_separate_installations_do_not_contend_on_shared_backend():
    shared = InProcessLeaseBackend()
    configure_leases(shared)
    try:
        cap_kwargs = {"cross_replica_caps": True, "max_streams_per_user": 1}
        url = f"{URL}?c=records"
        async with (
            web_app(user=session_user(), installation_id="inst-a", **cap_kwargs) as app_a,
            web_app(user=session_user(), installation_id="inst-b", **cap_kwargs) as app_b,
        ):
            register_channel(app_a, ChannelSpec("records"))
            register_channel(app_b, ChannelSpec("records"))
            async with (
                streaming_request(app_a, url=url) as (frames_a, _),
                streaming_request(app_b, url=url) as (frames_b, _),
            ):
                hello((await asyncio.wait_for(frames_a.get(), 3))["body"])
                hello((await asyncio.wait_for(frames_b.get(), 3))["body"])
    finally:
        reset_lease_backend()
