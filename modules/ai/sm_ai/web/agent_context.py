"""Request-to-AiRequestContext builder and agent/scope authorization helpers."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from simple_module_hosting.auth.permissions import ensure_resolved_permissions
from sqlalchemy.ext.asyncio import AsyncSession

from sm_ai.agents.registry import get_agent, is_agent_permitted
from sm_ai.agents.types import AgentDefinition, AiRequestContext
from sm_ai.core import services, tenancy
from sm_ai.threads.protocol import ThreadRecord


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


async def build_request_context(
    request: Request,
    *,
    tenant_id: str,
    session: AsyncSession | None = None,
    scope_type: str | None = None,
    scope_id: str | None = None,
    request_metadata: dict[str, Any] | None = None,
) -> AiRequestContext:
    """Build ``AiRequestContext`` from the authenticated request principal."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = str(getattr(user, "id", "") or "").strip()
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return AiRequestContext(
        tenant_id=tenant_id,
        user_id=user_id,
        roles=_extract_roles(user),
        permissions=await _extract_permissions(request),
        scope_type=scope_type,
        scope_id=scope_id,
        session=session,
        request_metadata=dict(request_metadata) if request_metadata else {},
    )


async def authorize_agent_and_scope(
    definition: AgentDefinition[Any],
    context: AiRequestContext,
) -> None:
    """Enforce both agent permission/role gates and optional ``authorize_scope``."""
    if not is_agent_permitted(definition, context):
        raise HTTPException(status_code=403, detail="Agent access denied")
    if definition.authorize_scope is not None:
        allowed = await definition.authorize_scope(context, context.scope_type, context.scope_id)
        if not allowed:
            raise HTTPException(status_code=403, detail="Scope access denied")


async def load_authorized_thread(
    request: Request,
    db: AsyncSession,
    thread_id: str,
    *,
    request_metadata: dict[str, Any] | None = None,
) -> tuple[ThreadRecord, AgentDefinition[Any], AiRequestContext]:
    """Load a user's thread in the bound tenant and enforce agent + scope authorization."""
    tenant_id = tenancy.bound_tenant()
    app_services = services.get_app_services(request.app)
    base_ctx = await build_request_context(
        request, tenant_id=tenant_id, session=db, request_metadata=request_metadata
    )
    thread = await app_services.thread_store.get_thread(db, thread_id, user_id=base_ctx.user_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    definition = get_agent(request.app, thread.agent_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    context = await build_request_context(
        request,
        tenant_id=tenant_id,
        session=db,
        scope_type=thread.scope_type,
        scope_id=thread.scope_id,
        request_metadata=request_metadata,
    )
    await authorize_agent_and_scope(definition, context)
    return thread, definition, context
