"""Administrative diagnostics for the current replica."""

from fastapi import APIRouter, Depends, HTTPException, Request
from simple_module_hosting.auth.permissions import RequiresPermission

from sm_realtime.contracts import broadcast
from sm_realtime.core.constants import CHANNEL_DIAGNOSTICS, PERM_VIEW_DIAGNOSTICS
from sm_realtime.core.settings import get_app_services
from sm_realtime.web.diagnostics import diagnostics_stats, diagnostics_tenant

router = APIRouter(dependencies=[Depends(RequiresPermission(PERM_VIEW_DIAGNOSTICS))])


@router.get("/stats")
async def get_stats(request: Request) -> dict:
    stats = diagnostics_stats(request, diagnostics_tenant(request))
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
