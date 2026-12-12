import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from simple_module_core.access.tenancy import TenancyMode
from simple_module_hosting.boot._module_routes import wire_module_routes
from sm_realtime.core.settings import get_app_services
from sm_realtime.hub.hub import topic
from sm_realtime.module import RealtimeModule
from sm_realtime.web.sse import stream_events

URL = "/realtime/stream"
HOST = "http://testserver"


@asynccontextmanager
async def web_app(
    *,
    user=None,
    tenant="t1",
    permissions=(),
    installation_id: str | None = "test-install",
    **settings,
):
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        tenancy=TenancyMode.MULTI, settings=SimpleNamespace(redis_url=None)
    )
    services = get_app_services(app)
    services.settings = type(services.settings)(**settings)
    module = RealtimeModule()

    @app.middleware("http")
    async def attach_principal(request, call_next):
        request.state.user = user
        request.state.tenant_id = tenant
        request.state.resolved_permissions = set(permissions)
        return await call_next(request)

    wire_module_routes(app, module)
    module.register_middleware(app)
    from sm_realtime import module as realtime_module
    from sm_realtime.hub.channel_name import realtime_channel

    orig_web_channel = realtime_module.web_channel
    if installation_id is not None:

        async def _fake_web_channel(_app):
            return realtime_channel(installation_id)

        realtime_module.web_channel = _fake_web_channel
    try:
        await module.on_startup(app)
    finally:
        realtime_module.web_channel = orig_web_channel
    try:
        yield app
    finally:
        await module.on_shutdown(app)


def session_user():
    return SimpleNamespace(id="u1", auth_kind="session", roles=())


def hello(body: bytes) -> dict:
    event, data, *_ = body.decode().splitlines()
    assert event == "event: hello"
    return json.loads(data.removeprefix("data: "))


@asynccontextmanager
async def streaming_request(app, *, url=URL, headers=None):
    """Read body frames at the outer ASGI send boundary of an HTTPX request.

    HTTPX's ASGITransport joins body chunks after the ASGI app returns, even
    with client.stream(). Observe them as the app sends them, and simulate a
    client disconnect on context exit through the ASGI receive boundary.
    """
    disconnect = asyncio.Event()
    frames = asyncio.Queue()

    async def observe(scope, receive, send):
        first_receive = True

        async def receive_with_disconnect():
            nonlocal first_receive
            if first_receive:
                first_receive = False
                return await receive()
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def observe_send(message):
            await send(message)
            if message["type"] == "http.response.body" and message.get("body"):
                frames.put_nowait(message)

        await app(scope, receive_with_disconnect, observe_send)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=observe, client=("127.0.0.1", 12345)), base_url=HOST
    ) as client:

        async def read():
            async with client.stream("GET", url, headers=headers) as response:
                return response.status_code, response.headers, await response.aread()

        task = asyncio.create_task(read())
        try:
            yield frames, task
        finally:
            disconnect.set()
            await asyncio.wait_for(task, 3)


async def get(app, *, url=URL, ip="127.0.0.1"):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(ip, 12345)), base_url=HOST
    ) as client:
        return await asyncio.wait_for(client.get(url), 3)


class ManualTimer:
    def __init__(self):
        self.now = 0.0
        self.pending = asyncio.Queue()

    def clock(self):
        return self.now

    async def wait(self, delay):
        tick = asyncio.Event()
        self.pending.put_nowait((delay, tick))
        await tick.wait()

    async def advance(self, seconds):
        delay, tick = await asyncio.wait_for(self.pending.get(), 1)
        assert delay == seconds
        self.now += seconds
        tick.set()


def open_events(hub, timer, *, on_heartbeat=None):
    stream = hub.open_stream("u1", "t1", {topic("t1", "records", None)})
    return stream_events(
        stream,
        heartbeat=15,
        max_age=900,
        reconnected=False,
        granted=["records"],
        denied=[],
        clock=timer.clock,
        timer=timer.wait,
        on_heartbeat=on_heartbeat,
    )
