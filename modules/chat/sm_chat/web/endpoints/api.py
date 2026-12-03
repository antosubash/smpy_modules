"""REST API endpoints for ``sm_chat``."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from simple_module_core.access.permissions import grants
from simple_module_hosting.auth.permissions import (
    RequiresPermission,
    ensure_resolved_permissions,
)
from sm_ai.contracts import AiRequestContext
from sm_ai.contracts import status as ai_status

from sm_chat.agent.toolset import provider_has_permitted_tools
from sm_chat.contracts import list_chat_providers
from sm_chat.core import constants, tenancy
from sm_chat.core.settings import current_settings

router = APIRouter(dependencies=[Depends(tenancy.bind_admin)])


class ChatProviderOut(BaseModel):
    id: str
    title: str


class ChatSuggestedPromptOut(BaseModel):
    id: str
    provider_id: str
    provider_title: str
    label: str
    prompt: str


class ChatContextOut(BaseModel):
    agent_id: str
    drawer_enabled: bool
    ai_configured: bool
    providers: list[ChatProviderOut]
    suggested_prompts: list[ChatSuggestedPromptOut]


def _extract_roles(user: Any) -> frozenset[str]:
    raw = getattr(user, "roles", None) or ()
    roles: set[str] = set()
    for item in raw:
        name = getattr(item, "name", None)
        roles.add(str(name if name is not None else item))
    return frozenset(roles)


async def _extract_permissions(request: Request) -> frozenset[str]:
    try:
        resolved = await ensure_resolved_permissions(request)
        return frozenset(str(p) for p in resolved)
    except Exception:
        fallback = getattr(request.state, "resolved_permissions", None) or ()
        return frozenset(str(p) for p in fallback)


@router.get(
    constants.ROUTE_CONTEXT,
    response_model=ChatContextOut,
    dependencies=[Depends(RequiresPermission(constants.PERM_USE))],
)
async def get_chat_context(request: Request) -> ChatContextOut:
    """Return permitted chat providers, starter prompts, and drawer/AI status."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = str(getattr(user, "id", "") or "").strip()
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    permissions = await _extract_permissions(request)
    ai_ctx = AiRequestContext(
        tenant_id=tenancy.bound_tenant(),
        user_id=user_id,
        roles=_extract_roles(user),
        permissions=permissions,
    )

    permitted_providers = [
        provider
        for provider in list_chat_providers(request.app)
        if provider_has_permitted_tools(provider, ai_ctx)
    ]

    prompts: list[ChatSuggestedPromptOut] = []
    for provider in permitted_providers:
        for item in provider.suggested_prompts:
            if item.required_permissions and not all(
                grants(permissions, perm) for perm in item.required_permissions
            ):
                continue
            prompts.append(
                ChatSuggestedPromptOut(
                    id=item.id,
                    provider_id=provider.id,
                    provider_title=provider.title,
                    label=item.label,
                    prompt=item.prompt,
                )
            )

    settings = current_settings(request.app)
    slot_status = ai_status()
    return ChatContextOut(
        agent_id=constants.AGENT_ID,
        drawer_enabled=settings.drawer_enabled,
        ai_configured=bool(slot_status.get(constants.AGENT_TIER, False)),
        providers=[ChatProviderOut(id=p.id, title=p.title) for p in permitted_providers],
        suggested_prompts=prompts,
    )
