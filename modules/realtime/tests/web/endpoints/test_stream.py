import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Request
from fastapi.routing import iter_route_contexts
from simple_module_hosting import Settings, create_app
from simple_module_hosting.auth.token_guard import GATE_PAGE, dependant_gate_kinds
from simple_module_hosting.pipeline._route_access import check_unguarded_api_routes
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import get_app_services
from sm_realtime.module import RealtimeModule
from tests.support.web import HOST, URL, get, hello, session_user, streaming_request, web_app


async def test_anonymous_401():
    async with web_app() as app:
        response = await get(app)
    assert response.status_code == 401
    assert response.json() == {"detail": "authentication_required"}


@pytest.mark.parametrize("auth_kind", ["token", "bearer", "pat", "service"])
async def test_token_principal_refused(auth_kind):
    user = session_user()
    user.auth_kind = auth_kind
    async with web_app(user=user) as app:
        route = next(route for route in iter_route_contexts(app.routes) if route.path == URL)
        assert GATE_PAGE in dependant_gate_kinds(route.dependant)
        assert (await get(app)).status_code in {401, 403}


async def test_disabled_returns_404():
    async with web_app(user=session_user(), enabled=False) as app:
        assert (await get(app)).status_code == 404


async def test_missing_tenant_is_refused():
    async with web_app(user=session_user(), tenant=None) as app:
        assert (await get(app)).status_code == 403
        assert get_app_services(app).hub.count() == 0


async def test_hello_lists_granted_and_denied():
    async with web_app(user=session_user(), permissions={"records.view"}) as app:
        register_channel(app, ChannelSpec("records", permission="records.view"))
        register_channel(app, ChannelSpec("private", permission="private.view"))
        async with streaming_request(app, url=f"{URL}?c=records:a&c=private") as (frames, _):
            data = hello((await asyncio.wait_for(frames.get(), 3))["body"])
            assert data["granted"] == ["records:a"]
            assert data["denied"] == ["private"]
            assert data["heartbeat"] == 15
            assert 810 <= data["max_age"] <= 990
            assert data["stream"]
            assert data["reconnected"] is False


@pytest.mark.parametrize("query", ["", "?c=INVALID!", "?c=unknown:1", "?c=private"])
async def test_empty_or_rejected_topics_return_204_without_using_cap_slot(query):
    async with web_app(user=session_user(), max_streams_per_user=1) as app:
        register_channel(app, ChannelSpec("records"))
        register_channel(app, ChannelSpec("private", permission="private.view"))
        for _ in range(3):
            response = await get(app, url=f"{URL}{query}")
            assert response.status_code == 204
            assert response.headers["cache-control"] == "no-store"
        assert get_app_services(app).hub.count() == 0
        async with streaming_request(app, url=f"{URL}?c=records") as (frames, _):
            assert hello((await asyncio.wait_for(frames.get(), 3))["body"])["granted"] == [
                "records"
            ]


async def test_head_probe_reports_status_without_consuming_cap_slot():
    async with (
        web_app() as anon_app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=anon_app), base_url=HOST) as client,
    ):
        response = await client.head(f"{URL}?c=records")
        assert response.status_code == 401
        assert response.content == b""

    async with (
        web_app(user=session_user(), max_streams_per_user=1) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=HOST) as client,
    ):
        register_channel(app, ChannelSpec("records"))
        empty = await client.head(f"{URL}?c=unknown")
        assert empty.status_code == 204
        assert empty.content == b""
        ok = await client.head(f"{URL}?c=records")
        assert ok.status_code == 200
        assert ok.content == b""
        assert get_app_services(app).hub.count() == 0
        async with streaming_request(app, url=f"{URL}?c=records") as (frames, _):
            assert hello((await asyncio.wait_for(frames.get(), 3))["body"])["granted"] == [
                "records"
            ]


async def test_authorizer_exception_returns_retryable_503_until_recovery():
    failing = True

    async def authorize(_request, _principal, _key):
        if failing:
            raise RuntimeError("database unavailable")
        return True

    async with (
        web_app(user=session_user()) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=HOST) as client,
    ):
        register_channel(app, ChannelSpec("records", authorize=authorize))
        get_err = await client.get(f"{URL}?c=records")
        assert get_err.status_code == 503
        assert get_err.json() == {"detail": "authorization_unavailable"}
        head_err = await client.head(f"{URL}?c=records")
        assert head_err.status_code == 503
        assert head_err.content == b""

        failing = False
        assert (await client.head(f"{URL}?c=records")).status_code == 200
        async with streaming_request(app, url=f"{URL}?c=records") as (frames, _):
            assert hello((await asyncio.wait_for(frames.get(), 3))["body"])["granted"] == [
                "records"
            ]


async def test_reconnected_flag_from_last_event_id():
    async with web_app(user=session_user()) as app:
        register_channel(app, ChannelSpec("records"))
        async with streaming_request(
            app, url=f"{URL}?c=records", headers={"Last-Event-ID": ""}
        ) as (frames, _):
            assert hello((await asyncio.wait_for(frames.get(), 3))["body"])["reconnected"] is True


@pytest.mark.parametrize(
    ("auth_kind", "enabled"), [("session", True), ("session", False), ("token", True), (None, True)]
)
async def test_shared_props_session_only(auth_kind, enabled):
    from sm_realtime.web.shared_props import realtime_shared_props, tenant_stream_url

    user = session_user() if auth_kind else None
    if user:
        user.auth_kind = auth_kind
    async with web_app(user=user, enabled=enabled, client_throttle_ms=2000) as app:
        state = {"user": user, "tenant_id": "t1"}
        request = Request({"type": "http", "app": app, "state": state})
        url = tenant_stream_url("t1")
        expected = (
            {"realtime": {"enabled": True, "url": url, "throttleMs": 2000}}
            if auth_kind == "session" and enabled
            else {}
        )
        assert await realtime_shared_props(request) == expected
        assert realtime_shared_props in app.state.inertia_shared_providers
        # Without a resolved tenant the stream would be refused, so no client config.
        no_tenant = Request({"type": "http", "app": app, "state": {"user": user}})
        assert await realtime_shared_props(no_tenant) == {}


async def test_full_framework_stack_streams_hello_incrementally(tmp_path):
    async def resolve_user(request):
        return session_user() if request.headers.get("x-test-session") else None

    app = create_app(
        Settings(
            environment="testing",
            modules_enabled=["auth", "realtime"],
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'stream.db'}",
            redis_url=None,
        )
    )
    app.state.auth.auth_provider = SimpleNamespace(
        resolve_user=resolve_user,
        is_bearer_request=lambda _: False,
        get_login_url=lambda *_: "/login",
    )
    module = RealtimeModule()
    await module.on_startup(app)
    try:
        register_channel(app, ChannelSpec("records"))
        assert not check_unguarded_api_routes(app)
        anonymous = await get(app)
        assert anonymous.status_code == 401
        assert anonymous.json() == {"detail": "authentication_required"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=HOST
        ) as client:
            assert (await client.head(f"{URL}?c=records")).status_code == 401

        async with streaming_request(
            app,
            url=f"{URL}?c=records",
            headers={"X-Test-Session": "yes", "Accept-Encoding": "gzip"},
        ) as (frames, response):
            frame = await asyncio.wait_for(frames.get(), 3)
            assert frame["more_body"]
            assert hello(frame["body"])["granted"] == ["records"]
            assert get_app_services(app).hub.count() == 1
            assert not response.done()
            await get_app_services(app).hub.shutdown()
            status, headers, body = await asyncio.wait_for(response, 3)
            assert status == 200
            assert headers["content-type"].startswith("text/event-stream")
            assert headers["cache-control"] == "no-store"
            assert headers["x-accel-buffering"] == "no"
            assert b'event: bye\ndata: {"reason":"shutdown"}\n\n' in body
    finally:
        await module.on_shutdown(app)


async def test_full_framework_stack_rejects_revocation_during_session_resolution(tmp_path):
    async def resolve_user(_request):
        await app.state.sm.invalidation.publish("users.session_version", "u1")
        return session_user()

    app = create_app(
        Settings(
            environment="testing",
            modules_enabled=["realtime", "auth"],
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'stream.db'}",
            redis_url=None,
        )
    )
    app.state.auth.auth_provider = SimpleNamespace(
        resolve_user=resolve_user,
        is_bearer_request=lambda _: False,
        get_login_url=lambda *_: "/login",
    )
    module = RealtimeModule()
    await module.on_startup(app)
    try:
        async with streaming_request(app) as (frames, response):
            frame = await asyncio.wait_for(frames.get(), 1)
            assert frame["body"] == b'{"detail":"authorization_changed"}'
            assert (await asyncio.wait_for(response, 1))[0] == 403
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=HOST
        ) as client:
            head_resp = await client.head(f"{URL}?c=records")
            assert head_resp.status_code == 403
            assert head_resp.content == b""
    finally:
        await module.on_shutdown(app)


@pytest.mark.parametrize("limit", ["user", "tenant", "ip"])
async def test_caps_429_per_user_tenant_ip(limit):
    async with web_app(user=session_user(), **{f"max_streams_per_{limit}": 1}) as app:
        register_channel(app, ChannelSpec("records"))
        url = f"{URL}?c=records"
        async with streaming_request(app, url=url) as (frames, _):
            hello((await asyncio.wait_for(frames.get(), 3))["body"])
            response = await get(app, url=url)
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
