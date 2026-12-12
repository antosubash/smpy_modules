"""Admin Inertia page for notification delivery status and retries."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from simple_module_db.engine.deps import get_db
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sm_notifications.core import constants
from sm_notifications.delivery.dashboard import delivery_dashboard
from sm_notifications.web.endpoints.deps import Tenant, can_retry, require_view

router = APIRouter(dependencies=[require_view])


@router.get(constants.ADMIN_DELIVERIES_PATH, response_model=None)
async def deliveries_page(
    request: Request,
    inertia: InertiaDep,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    data = await delivery_dashboard(db)
    props = {**data, "can_retry": await can_retry(request)}
    return await inertia.render(constants.PAGE_DELIVERIES, props)
