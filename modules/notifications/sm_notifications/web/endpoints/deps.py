"""Request-scoped dependencies shared by the notifications JSON API and admin views."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from simple_module_core.access.permissions import grants
from simple_module_hosting.auth.permissions import RequiresPermission, ensure_resolved_permissions
from simple_module_hosting.auth.token_guard import is_token_principal

from sm_notifications.core import constants
from sm_notifications.core.tenancy import bind_admin

Tenant = Annotated[str, Depends(bind_admin)]

require_view = Depends(RequiresPermission(constants.PERM_VIEW, constants.PERM_MANAGE))
require_manage = Depends(RequiresPermission(constants.PERM_MANAGE))


async def can_retry(request: Request) -> bool:
    """Whether the current caller holds ``notifications.manage`` (retry permission)."""
    permissions = await ensure_resolved_permissions(request)
    return grants(permissions, constants.PERM_MANAGE)


def current_user_id(request: Request) -> str:
    """The signed-in user's id: 401 with none, 403 for an API token or service principal.

    Notifications belong to people; a scoped token never reads or edits them.
    """
    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None)
    if user is None or user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if is_token_principal(user):
        raise HTTPException(status_code=403, detail="Not available to API tokens")
    return str(user_id)


UserId = Annotated[str, Depends(current_user_id)]
