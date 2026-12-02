"""Inertia view endpoint for the GeoWiki Demo workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sm_ai.contracts import status

from geowiki_demo import constants
from geowiki_demo.domain.store import CAMPAIGNS, get_store

router = APIRouter()


@router.get(
    "/",
    response_model=None,
    dependencies=[Depends(RequiresPermission(constants.PERM_LABEL))],
)
async def workspace_page(request: Request, inertia: InertiaDep) -> InertiaResponse:
    """Render the GeoWiki Demo workspace with initial campaign, parcels, and AI slots."""
    store = get_store(request.app)
    return await inertia.render(
        constants.PAGE_WORKSPACE,
        {
            "agentId": constants.AGENT_ASSISTANT_ID,
            "campaign": CAMPAIGNS[constants.DEFAULT_CAMPAIGN_ID],
            "initialParcels": store.list_parcels(constants.DEFAULT_CAMPAIGN_ID),
            "aiSlots": dict(status()),
        },
    )
