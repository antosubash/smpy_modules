"""Request-scoped dependencies shared by the workflows views and JSON API."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Path
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.auth.resource_deps import resource_principal

from sm_workflows.core import constants
from sm_workflows.core.tenancy import bind_admin
from sm_workflows.web.queries import Actor

require_view = Depends(RequiresPermission(constants.PERM_VIEW))
require_manage = Depends(RequiresPermission(constants.PERM_MANAGE))
require_resume = Depends(RequiresPermission(constants.PERM_RESUME))

# One definition so every run-id path parameter shares the same length cap.
RunId = Path(max_length=constants.RUN_ID_LEN)

Tenant = Annotated[str, Depends(bind_admin)]

# The framework's view of the caller: user id, resolved permissions and roles.
Principal = Annotated[ResourcePrincipal, Depends(resource_principal)]


async def _signed_in(principal: Principal) -> None:
    if principal.user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required")


# Any signed-in user, whatever they hold: the approval page and the inbox are
# for approvers, who often have no workflows permission.
require_signed_in = Depends(_signed_in)


async def current_actor(principal: Principal) -> Actor:
    return Actor.of(principal)


CurrentActor = Annotated[Actor, Depends(current_actor)]
