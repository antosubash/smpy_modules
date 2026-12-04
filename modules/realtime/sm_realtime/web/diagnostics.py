"""Diagnostics data shared by the diagnostics page and its API."""

from fastapi import HTTPException, Request

from sm_realtime.core.settings import get_app_services
from sm_realtime.web.tenant import resolve_request_tenant


def diagnostics_tenant(request: Request) -> str:
    tenant = resolve_request_tenant(request)
    if tenant is None:
        raise HTTPException(status_code=403, detail="tenant_required")
    return tenant


def diagnostics_stats(request: Request, tenant: str) -> dict:
    services = get_app_services(request.app)
    hub = services.hub
    settings = services.settings
    # Tenant admins see only their own tenant's streams, never the replica's.
    stats = hub.stats(tenant) if hub else {"streams": 0, "by_channel": {}}
    return {
        **stats,
        "mine": hub.count(user=str(request.state.user.id), tenant=tenant) if hub else 0,
        "transport": "redis" if services.transport else "in-process",
        "caps": {
            "per_user": settings.max_streams_per_user,
            "per_tenant": settings.max_streams_per_tenant,
            "per_ip": settings.max_streams_per_ip,
        },
    }
