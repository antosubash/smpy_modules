"""The admin diagnostics page, served under the module's admin surface."""

from fastapi import APIRouter, Depends, Request
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse

from sm_realtime.core.constants import _PAGE_DIAGNOSTICS, PERM_VIEW_DIAGNOSTICS
from sm_realtime.core.settings import get_app_services
from sm_realtime.web.diagnostics import diagnostics_stats, diagnostics_tenant

router = APIRouter()


@router.get(
    "/",
    response_model=None,
    dependencies=[Depends(RequiresPermission(PERM_VIEW_DIAGNOSTICS))],
)
async def diagnostics(request: Request, inertia: InertiaDep) -> InertiaResponse:
    tenant = diagnostics_tenant(request)
    services = get_app_services(request.app)
    return await inertia.render(
        _PAGE_DIAGNOSTICS,
        {
            "pings": lambda: services.pings.get(tenant, 0),
            "stats": lambda: diagnostics_stats(request, tenant),
        },
    )
