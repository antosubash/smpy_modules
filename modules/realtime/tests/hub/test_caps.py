import asyncio

import pytest
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import RealtimeSettings, get_app_services
from sm_realtime.hub.caps import StreamCaps
from tests.support.web import URL, get, hello, session_user, streaming_request, web_app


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


@pytest.mark.parametrize("limit", ["user", "tenant", "ip"])
async def test_caps_429_per_user_tenant_ip(limit):
    async with (
        web_app(user=session_user(), **{f"max_streams_per_{limit}": 1}) as app,
        streaming_request(app) as (frames, _),
    ):
        hello((await asyncio.wait_for(frames.get(), 3))["body"])
        response = await get(app)
        assert response.status_code == 429
        assert response.headers["retry-after"] == "30"


async def test_disconnect_releases_slot():
    async with web_app(user=session_user(), max_streams_per_user=1) as app:
        register_channel(app, ChannelSpec("records"))
        hub = get_app_services(app).hub
        url = f"{URL}?c=records"
        async with streaming_request(app, url=url) as (frames, _):
            hello((await asyncio.wait_for(frames.get(), 3))["body"])
            assert hub.stats() == {"streams": 1, "by_channel": {"records": 1}}
        assert hub.count() == 0
        assert hub.stats()["by_channel"] == {}
        async with streaming_request(app, url=url) as (frames, _):
            assert hello((await asyncio.wait_for(frames.get(), 3))["body"])["granted"] == [
                "records"
            ]
