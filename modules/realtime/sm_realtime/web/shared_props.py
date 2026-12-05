"""Inertia configuration for session users."""

import hashlib

from fastapi import Request
from simple_module_hosting.auth.token_guard import is_token_principal

from sm_realtime.core.constants import PACKAGE, STREAM_URL
from sm_realtime.core.settings import RealtimeServices
from sm_realtime.web.tenant import resolve_request_tenant


def tenant_stream_url(tenant: str) -> str:
    """Stream URL that changes with the tenant, so a tenant switch reconnects the client.

    The stream ignores ``t``; it resolves the tenant from the request. The marker
    is a digest so the URL does not carry the tenant identifier itself.
    """
    marker = hashlib.sha256(tenant.encode()).hexdigest()[:16]
    return f"{STREAM_URL}?t={marker}"


def is_session_request(request: Request) -> bool:
    user = getattr(request.state, "user", None)
    return getattr(user, "auth_kind", None) == "session" and not is_token_principal(user)


async def realtime_shared_props(request: Request) -> dict[str, dict[str, bool | str | int]]:
    services = getattr(request.app.state, PACKAGE, None)
    if not is_session_request(request) or not isinstance(services, RealtimeServices):
        return {}
    if services.hub is None or services.hub.closing.is_set():
        return {}
    tenant = resolve_request_tenant(request)
    if tenant is None:
        return {}
    return {
        "realtime": {
            "enabled": True,
            "url": tenant_stream_url(tenant),
            "throttleMs": services.settings.client_throttle_ms,
        }
    }
