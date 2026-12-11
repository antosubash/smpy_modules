"""Inertia shared prop ``notifications: {unread}`` for session users.

The prop is lazy: its loader only runs when Inertia includes ``notifications`` in
the rendered response (skipped on partial reloads for other props and on the inbox
page where the page prop overrides it). Any failure is logged by exception class
only and degrades cleanly without breaking the page.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Request
from simple_module_hosting.auth.token_guard import is_token_principal

from sm_notifications.core import constants
from sm_notifications.core.tenancy import resolve_admin, tenant_scope
from sm_notifications.inbox import queries

logger = logging.getLogger(__name__)


def notifications_shared_props(request: Request) -> dict[str, Any]:
    """Lazy ``{"notifications": loader}`` for a signed-in person; ``{}`` otherwise."""
    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None)
    if user is None or user_id is None or is_token_principal(user):
        return {}
    try:
        tenant = resolve_admin(request)
    except HTTPException:  # no tenant this user may read: an expected refusal
        return {}
    except Exception as exc:
        logger.warning("notifications: unread count unavailable (%s)", type(exc).__name__)
        return {}

    uid = str(user_id)

    async def load() -> dict[str, int] | None:
        try:
            db = request.app.state.sm.db
            with tenant_scope(tenant):
                async with db.session_factory() as session:
                    unread = await queries.unread(session, uid)
        except Exception as exc:
            logger.warning("notifications: unread count unavailable (%s)", type(exc).__name__)
            return None
        return {"unread": unread}

    return {constants.SHARED_PROP: load}
