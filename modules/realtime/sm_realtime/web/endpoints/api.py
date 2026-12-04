"""Administrative diagnostics for the current replica."""

from fastapi import APIRouter, Depends, HTTPException, Request
from simple_module_core.access.tenancy import TenancyMode, request_tenant_id
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.pipeline.tenancy import single_tenant_id, tenancy_mode

from sm_realtime.contracts import broadcast
from sm_realtime.core.constants import CHANNEL_DIAGNOSTICS, PERM_VIEW_DIAGNOSTICS
from sm_realtime.core.settings import get_app_services

router = APIRouter(dependencies=[Depends(RequiresPermission(PERM_VIEW_DIAGNOSTICS))])


def diagnostics_tenant(request: Request) -> str:
    tenant = request_tenant_id(request)
    if tenant is not None:
        return tenant
    if tenancy_mode(request.app) is TenancyMode.MULTI:
        raise HTTPException(status_code=403, detail="tenant_required")
    return single_tenant_id(request.app)


def diagnostics_stats(request: Request) -> dict:
    services = get_app_services(request.app)
    hub = services.hub
    settings = services.settings
    # Tenant admins see only their own tenant's streams, never the replica's.
    tenant = diagnostics_tenant(request)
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


@router.get("/stats")
async def get_stats(request: Request) -> dict:
    stats = diagnostics_stats(request)
    transport = get_app_services(request.app).transport
    if transport is not None:
        stats["redis_healthy"] = await transport.ping()
    return stats


@router.post("/test")
async def send_test_event(request: Request) -> dict[str, int]:
    services = get_app_services(request.app)
    if services.hub is None:
        raise HTTPException(status_code=404, detail="not_found")
    tenant = diagnostics_tenant(request)
    count = services.pings[tenant] = services.pings.get(tenant, 0) + 1
    await broadcast(CHANNEL_DIAGNOSTICS, only=("pings", "stats"), to_others=False, tenant_id=tenant)
    return {"pings": count}
