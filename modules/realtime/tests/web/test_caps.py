import asyncio

import pytest
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import RealtimeSettings, get_app_services
from sm_realtime.web.caps import StreamCaps
from tests.support.web import URL, get, hello, session_user, streaming_request, web_app


@pytest.mark.parametrize(
    ("limit", "matching"),
    [
        ("user", ("u1", "t2", "ip2")),
        ("tenant", ("u2", "t1", "ip2")),
        ("ip", ("u2", "t2", "ip1")),
    ],
)
def test_caps_use_independent_keys_and_reject_atomically(limit, matching):
    caps = StreamCaps()
    settings = RealtimeSettings()
    users = [("u1", f"t{i}", f"ip{i}") for i in range(3, 8)]
    tenants = [(f"u{i}", "t1", f"ip{i}") for i in range(3, 503)]
    ips = [(f"u{i}", f"t{i}", "ip1") for i in range(3, 23)]
    originals = {"user": users, "tenant": tenants, "ip": ips}[limit]
    assert len(originals) == getattr(settings, f"max_streams_per_{limit}")
    for original in originals:
        assert caps.try_acquire(*original, settings) is None
    assert caps.try_acquire(*matching, settings) == limit
    caps.release(*originals[0])
    assert caps.try_acquire(*matching, settings) is None
    caps.release(*matching)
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
