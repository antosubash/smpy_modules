"""Request-scoped dependencies shared by the webhooks admin API and views."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from simple_module_core.access.permissions import grants
from simple_module_hosting.auth.permissions import RequiresPermission, ensure_resolved_permissions

from sm_webhooks.core import constants
from sm_webhooks.core.tenancy import bind_admin

Tenant = Annotated[str, Depends(bind_admin)]

require_view = Depends(RequiresPermission(constants.PERM_VIEW, constants.PERM_MANAGE))
require_manage = Depends(RequiresPermission(constants.PERM_MANAGE))


async def can_manage(request: Request) -> bool:
    """Whether the caller holds ``webhooks.manage``."""
    permissions = await ensure_resolved_permissions(request)
    return grants(permissions, constants.PERM_MANAGE)


def actor_user_id(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None)
    return str(user_id) if user_id is not None else None
