"""Admin Inertia page for managing webhook endpoints and inspecting deliveries."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from simple_module_db.engine.deps import get_db
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sm_webhooks.contracts.registry import all_events
from sm_webhooks.core import constants
from sm_webhooks.web.endpoints.deps import Tenant, can_manage, require_view
from sm_webhooks.web.services import deliveries as delivery_svc
from sm_webhooks.web.services import endpoints as endpoint_svc

router = APIRouter(dependencies=[require_view])


@router.get(constants.ADMIN_INDEX_PATH, response_model=None)
async def webhooks_index_page(
    request: Request,
    inertia: InertiaDep,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    endpoints = await endpoint_svc.list_endpoints(db)
    deliveries = await delivery_svc.list_deliveries(db)
    events = [
        {
            "name": spec.name,
            "label_key": spec.label_key,
            "description_key": spec.description_key,
        }
        for spec in all_events()
    ]
    props = {
        "endpoints": [ep.model_dump(mode="json") for ep in endpoints],
        "deliveries": [d.model_dump(mode="json") for d in deliveries.items],
        "deliveries_total": deliveries.total,
        "events": events,
        "can_manage": await can_manage(request),
    }
    return await inertia.render(constants.PAGE_INDEX, props)
