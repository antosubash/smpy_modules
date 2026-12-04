"""Inertia configuration for session users."""

from fastapi import Request
from simple_module_hosting.auth.token_guard import is_token_principal

from sm_realtime.core.constants import PACKAGE, STREAM_URL
from sm_realtime.core.settings import RealtimeServices


def is_session_request(request: Request) -> bool:
    user = getattr(request.state, "user", None)
    return getattr(user, "auth_kind", None) == "session" and not is_token_principal(user)


async def realtime_shared_props(request: Request) -> dict[str, dict[str, bool | str | int]]:
    services = getattr(request.app.state, PACKAGE, None)
    if not is_session_request(request) or not isinstance(services, RealtimeServices):
        return {}
    if services.hub is None or services.hub.closing.is_set():
        return {}
    return {
        "realtime": {
            "enabled": True,
            "url": STREAM_URL,
            "throttleMs": services.settings.client_throttle_ms,
        }
    }
