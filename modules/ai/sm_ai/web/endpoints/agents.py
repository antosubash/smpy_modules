"""REST endpoint listing registered AI agents permitted for the current user."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from sm_ai.agents.registry import list_permitted_agents
from sm_ai.contracts.status import status
from sm_ai.core import constants, tenancy
from sm_ai.web.agent_context import build_request_context

router = APIRouter(dependencies=[Depends(tenancy.bind_admin)])


class AgentOut(BaseModel):
    id: str
    title: str
    tier: constants.ModelTier
    available: bool


class AgentListOut(BaseModel):
    agents: list[AgentOut]


@router.get(constants.ROUTE_AGENTS, response_model=AgentListOut)
async def list_agents(request: Request) -> AgentListOut:
    """Return registered agents the authenticated principal is permitted to invoke."""
    context = await build_request_context(request, tenant_id=tenancy.bound_tenant())
    permitted = list_permitted_agents(request.app, context)
    slot_status = status()
    items = [
        AgentOut(
            id=defn.id,
            title=defn.title,
            tier=defn.tier,
            available=(defn.agent.model is not None) or bool(slot_status.get(defn.tier, False)),
        )
        for defn in permitted
    ]
    return AgentListOut(agents=items)
