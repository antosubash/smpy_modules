"""Inertia shared prop ``notifications: {unread}`` for session users."""

from __future__ import annotations

from fastapi import HTTPException, Request
from simple_module_hosting.auth.token_guard import is_token_principal

from sm_notifications.core import constants
from sm_notifications.core.tenancy import resolve_admin, tenant_scope
from sm_notifications.inbox import queries


async def notifications_shared_props(request: Request) -> dict[str, dict[str, int]]:
    """``{"notifications": {"unread": n}}`` for a signed-in person; ``{}`` otherwise."""
    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None)
    if user is None or user_id is None or is_token_principal(user):
        return {}
    try:
        tenant = resolve_admin(request)
    except HTTPException:
        return {}
    db = request.app.state.sm.db
    with tenant_scope(tenant):
        async with db.session_factory() as session:
            unread = await queries.unread(session, str(user_id))
    return {constants.SHARED_PROP: {"unread": unread}}
