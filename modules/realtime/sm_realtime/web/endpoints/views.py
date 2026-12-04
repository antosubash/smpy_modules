"""The session-only SSE view, with authorization before the response starts."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from random import SystemRandom

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive, Scope, Send

from sm_realtime.core.constants import _PAGE_DIAGNOSTICS, STREAM_PATH
from sm_realtime.core.settings import get_app_services
from sm_realtime.hub.hub import topic
from sm_realtime.web.endpoints.api import diagnostics_stats, diagnostics_tenant
from sm_realtime.web.shared_props import is_session_request
from sm_realtime.web.sse import stream_events
from sm_realtime.web.tenant import resolve_request_tenant
from sm_realtime.web.topics import authorize_topics, parse_topics

router = APIRouter()
logger = logging.getLogger(__name__)
_jitter = SystemRandom().uniform
# A client that stops reading fills the socket buffer and blocks every send,
# which would keep its cap slot past the stream's lifetime or a shutdown.
SEND_TIMEOUT_SECONDS = 30.0


async def diagnostics(request: Request, inertia: InertiaDep) -> InertiaResponse:
    tenant = diagnostics_tenant(request)
    services = get_app_services(request.app)
    return await inertia.render(
        _PAGE_DIAGNOSTICS,
        {
            "pings": lambda: services.pings.get(tenant, 0),
            "stats": lambda: diagnostics_stats(request),
        },
    )


class _StreamResponse(StreamingResponse):
    def __init__(self, events: AsyncGenerator[str, None], cleanup: Callable[[], None]) -> None:
        super().__init__(
            events,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
        self._events = events
        self._cleanup = cleanup

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_deadline(message: Message) -> None:
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                await send(message)

        try:
            async with aclosing(self._events):
                await super().__call__(scope, receive, send_with_deadline)
        except (TimeoutError, ClientDisconnect):
            # Starlette reports a failed send (TimeoutError is an OSError) as
            # ClientDisconnect under ASGI 2.4; either way the stream is over.
            logger.debug("Realtime stream ended by a stalled or gone client")
        finally:
            # A disconnect can interrupt the first send before iteration starts.
            self._cleanup()


@router.get(STREAM_PATH, response_class=StreamingResponse)
async def realtime_stream(request: Request) -> Response:
    services = get_app_services(request.app)
    hub = services.hub
    if hub is None:
        return JSONResponse({"detail": "not_found"}, status_code=404)
    if not is_session_request(request):
        return JSONResponse({"detail": "authentication_required"}, status_code=401)

    tenant = resolve_request_tenant(request)
    if tenant is None:
        return JSONResponse({"detail": "tenant_required"}, status_code=403)

    generation = getattr(request.state, "realtime_revocation_generation", hub.revocation_generation)
    parsed = parse_topics(request.query_params.getlist("c"))
    granted, denied, approved = await authorize_topics(request, services.channels, parsed)
    if generation != hub.revocation_generation:
        return JSONResponse({"detail": "authorization_changed"}, status_code=403)
    topics = {topic(tenant, channel, key) for channel, key in approved}
    user = str(request.state.user.id)
    ip = request.client.host if request.client else ""
    settings = services.settings
    caps = services.caps
    if caps.try_acquire(user, tenant, ip, settings) is not None:
        return JSONResponse(
            {"detail": "stream_limit_reached"},
            status_code=429,
            headers={"Retry-After": "30"},
        )

    stream = hub.open_stream(user, tenant, ip, topics)
    released = False

    def cleanup() -> None:
        nonlocal released
        if not released:
            released = True
            hub.close_stream(stream)
            caps.release(user, tenant, ip)

    events = stream_events(
        hub,
        stream,
        heartbeat=settings.heartbeat_seconds,
        max_age=settings.max_stream_seconds * _jitter(0.9, 1.1),
        reconnected="last-event-id" in request.headers,
        granted=granted,
        denied=denied,
        on_close=cleanup,
    )
    return _StreamResponse(events, cleanup)
