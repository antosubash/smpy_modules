"""Bind the originating stream ID for the lifetime of an HTTP request."""

import re
from contextvars import ContextVar

from starlette.types import ASGIApp, Receive, Scope, Send

from sm_realtime.core.constants import HEADER_STREAM, PACKAGE

current_origin_stream: ContextVar[str | None] = ContextVar("realtime_origin_stream", default=None)
_HEADER = HEADER_STREAM.lower().encode("ascii")
_STREAM_ID = re.compile(rb"[0-9a-f]{32}")


class OriginStreamMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("method") in {"GET", "HEAD"}:
            app = scope.get("app")
            services = getattr(getattr(app, "state", None), PACKAGE, None)
            hub = services.hub if services is not None else None
            if hub is not None:
                # Capture before the inner middleware resolves the session and grants.
                scope.setdefault("state", {})["realtime_revocation_generation"] = (
                    hub.revocation_generation
                )

        values = [value for name, value in scope.get("headers", ()) if name.lower() == _HEADER]
        origin = (
            values[0].decode("ascii")
            if len(values) == 1 and _STREAM_ID.fullmatch(values[0])
            else None
        )
        token = current_origin_stream.set(origin)
        try:
            await self.app(scope, receive, send)
        finally:
            current_origin_stream.reset(token)
