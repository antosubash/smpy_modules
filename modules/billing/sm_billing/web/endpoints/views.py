"""Tenant billing screen (``/billing/``). Reads only; mutations go through the API.

The permission is checked in the handler rather than as a route dependency:
a signed-in user with no active tenant holds no ``tenant:*`` role yet, and
should be sent to pick an organisation, not shown a 403.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from simple_module_core.access.permissions import grants
from simple_module_db.engine.deps import get_db
from simple_module_hosting.auth.csrf import get_csrf_token
from simple_module_hosting.auth.permissions import resolved_permissions_for
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sm_billing.core import constants as c
from sm_billing.core import subjects
from sm_billing.core.context import billing_context, is_user_mode
from sm_billing.metering.admin import tenant_usage
from sm_billing.web.services.checkout import BillingService

router = APIRouter()

NO_TENANT_REDIRECT = "/tenants/?reason=tenant_required"


def _perm(request: Request, permission: str) -> bool:
    return grants(resolved_permissions_for(request), permission)


@router.get("/", response_model=None)
async def billing_page(
    request: Request, inertia: InertiaDep, db: AsyncSession = Depends(get_db)
) -> InertiaResponse | RedirectResponse:
    ctx = await billing_context(request, db)
    if ctx is None or (not ctx.restore and not _perm(request, c.PERM_VIEW)):
        if is_user_mode(request):
            # No organisation to pick in user mode: the chooser is never the answer.
            raise HTTPException(status_code=403, detail="Forbidden")
        return RedirectResponse(NO_TENANT_REDIRECT, status_code=303)
    service = BillingService(db, request.app, ctx.tenant_id)
    # Restore mode is pay-only: no plan changes from a suspended organisation.
    can_manage = (
        not ctx.restore and _perm(request, c.PERM_MANAGE) and ctx.role == c.TENANT_ROLE_OWNER
    )
    status = await service.status()
    usage = await tenant_usage(db, request.app, ctx.tenant_id)
    return await inertia.render(
        c._PAGE_BILLING,
        {
            "status": status.model_dump(mode="json"),
            "plans": [p.model_dump(mode="json") for p in await service.public_plans()],
            "usage": [u.model_dump(mode="json") for u in usage],
            "can_manage": can_manage,
            "restore": ctx.restore,
            "csrf_token": get_csrf_token(request),
            "checkout": request.query_params.get("checkout", ""),
            "subject_mode": subjects.subject_mode(request.app),
            "subject": ctx.tenant_id,
        },
    )
