import asyncio

import pytest
from simple_module_core.eventing.invalidation import InvalidationBus
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import get_app_services
from sm_realtime.module import RealtimeModule
from tests.support.web import hello, session_user, streaming_request, web_app


async def test_revocation_during_authorization_prevents_opening_stream():
    async with web_app(user=session_user()) as app:
        bus = InvalidationBus()
        RealtimeModule().register_invalidations(bus, app)
        hub = get_app_services(app).hub

        async def authorize(_request, _principal, _key):
            await bus.publish("users.session_version", "u1")
            return True

        register_channel(app, ChannelSpec("records", authorize=authorize))
        async with streaming_request(app, url="/realtime/stream?c=records:1") as (frames, response):
            frame = await asyncio.wait_for(frames.get(), 1)
            assert frame["body"] == b'{"detail":"authorization_changed"}'
            status, _, _ = await asyncio.wait_for(response, 1)
            assert status == 403
            assert hub.count() == 0


@pytest.mark.parametrize(
    ("channel", "key", "revoke_all"),
    [
        ("users.session_version", "u1", False),
        ("users.session_version", None, True),
        ("permissions", "u1", False),
        ("permissions", None, True),
        ("permissions.user_grants", "u1", False),
        ("permissions.role_grants", "editor", True),
        ("tenants.membership", "u1", False),
        ("tenants.membership", None, True),
    ],
)
async def test_revoked_bye_via_invalidation_bus(channel, key, revoke_all):
    async with web_app(user=session_user()) as app:
        register_channel(app, ChannelSpec("records"))
        bus = InvalidationBus()
        RealtimeModule().register_invalidations(bus, app)
        hub = get_app_services(app).hub
        other = hub.open_stream("u2", "t1", set())
        try:
            async with streaming_request(app, url="/realtime/stream?c=records") as (
                frames,
                response,
            ):
                hello((await asyncio.wait_for(frames.get(), 3))["body"])
                await bus.publish(channel, key)
                assert (await asyncio.wait_for(response, 3))[2].endswith(
                    b'event: bye\ndata: {"reason":"revoked"}\n\n'
                )
                assert other.closed_reason == ("revoked" if revoke_all else None)
        finally:
            hub.close_stream(other)
