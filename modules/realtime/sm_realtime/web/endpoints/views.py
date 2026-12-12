"""The session-only SSE view, with authorization before the response starts."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from random import SystemRandom

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive, Scope, Send

from sm_realtime.core.constants import STREAM_PATH
from sm_realtime.core.settings import get_app_services
from sm_realtime.hub.caps import CapBackendUnavailableError
from sm_realtime.hub.hub import topic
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
TERMINAL_SEND_TIMEOUT_SECONDS = 5.0


def _is_terminal_body(message: Message) -> bool:
    if message.get("type") != "http.response.body":
        return False
    body = message.get("body", b"")
    return message.get("more_body") is False or (
        isinstance(body, (bytes, bytearray)) and body.startswith(b"event: bye\n")
    )


class _StreamResponse(StreamingResponse):
    def __init__(
        self,
        events: AsyncGenerator[str, None],
        cleanup: Callable[[], Awaitable[None]],
        *,
        send_timeout: float | Callable[[], float] = SEND_TIMEOUT_SECONDS,
    ) -> None:
        super().__init__(
            events,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
        self._events = events
        self._cleanup = cleanup
        self._send_timeout = send_timeout

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_deadline(message: Message) -> None:
            timeout = self._send_timeout() if callable(self._send_timeout) else self._send_timeout
            if timeout <= 0:
                if not _is_terminal_body(message):
                    raise TimeoutError("Realtime send deadline exceeded")
                timeout = TERMINAL_SEND_TIMEOUT_SECONDS
            async with asyncio.timeout(timeout):
                await send(message)

        try:
            async with aclosing(self._events):
                await super().__call__(scope, receive, send_with_deadline)
        except (TimeoutError, ClientDisconnect):
            # Starlette reports a failed send (TimeoutError is an OSError) as
            # ClientDisconnect under ASGI 2.4; either way the stream is over.
            logger.debug("Realtime stream ended by a stalled or gone client")
        finally:
            # Own cleanup here so it also runs if the first send fails before iteration.
            await self._cleanup()


def _no_store_response(status_code: int) -> Response:
    return Response(status_code=status_code, headers={"Cache-Control": "no-store"})


def _error_response(request: Request, detail: str, status_code: int) -> Response:
    if request.method == "HEAD":
        return _no_store_response(status_code)
    return JSONResponse({"detail": detail}, status_code=status_code)


@router.head(STREAM_PATH, include_in_schema=False)
async def realtime_stream_head(request: Request) -> Response:
    return await realtime_stream(request)


@router.get(STREAM_PATH, response_class=StreamingResponse)
async def realtime_stream(request: Request) -> Response:
    services = get_app_services(request.app)
    hub = services.hub
    if hub is None:
        return _error_response(request, "not_found", 404)
    if not is_session_request(request):
        return _error_response(request, "authentication_required", 401)

    tenant = resolve_request_tenant(request)
    if tenant is None:
        return _error_response(request, "tenant_required", 403)

    generation = getattr(request.state, "realtime_revocation_generation", hub.revocation_generation)
    parsed = parse_topics(request.query_params.getlist("c"))
    granted, denied, approved, errored = await authorize_topics(request, services.channels, parsed)
    if generation != hub.revocation_generation:
        return _error_response(request, "authorization_changed", 403)
    if not approved:
        if errored:
            return _error_response(request, "authorization_unavailable", 503)
        return _no_store_response(204)
    if request.method == "HEAD":
        return _no_store_response(200)
    topics = {topic(tenant, channel, key) for channel, key in approved}
    user = str(request.state.user.id)
    ip = request.client.host if request.client else ""
    settings = services.settings
    caps = services.caps
    try:
        hold, _ = await caps.acquire(user, tenant, ip, settings)
    except CapBackendUnavailableError:
        return _error_response(request, "stream_limits_unavailable", 503)
    if hold is None:
        return JSONResponse(
            {"detail": "stream_limit_reached"},
            status_code=429,
            headers={"Retry-After": "30"},
        )
    if generation != hub.revocation_generation:
        await hold.release()
        return _error_response(request, "authorization_changed", 403)

    try:
        stream = hub.open_stream(user, tenant, topics)
    except BaseException:
        await hold.release()
        raise

    async def cleanup() -> None:
        hub.close_stream(stream)
        await hold.release()

    events = stream_events(
        stream,
        heartbeat=settings.heartbeat_seconds,
        max_age=settings.max_stream_seconds * _jitter(0.9, 1.1),
        reconnected="last-event-id" in request.headers,
        granted=granted,
        denied=denied,
        on_heartbeat=hold.refresh if hold.distributed else None,
        lease_started_at=hold.acquired_at if hold.distributed else None,
    )
    if hold.distributed:
        per_send_cap = min(SEND_TIMEOUT_SECONDS, float(settings.heartbeat_seconds))

        def send_timeout() -> float:
            remaining = hold.remaining_ttl()
            return min(per_send_cap, 0.0 if remaining is None else remaining)

        return _StreamResponse(events, cleanup, send_timeout=send_timeout)
    return _StreamResponse(events, cleanup)
