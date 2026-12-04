"""Request-scoped dependencies shared by the workflows views and JSON API."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.auth.resource_deps import resource_principal

from sm_workflows.core import constants
from sm_workflows.core.tenancy import bind_admin
from sm_workflows.web.queries import Actor

require_view = Depends(RequiresPermission(constants.PERM_VIEW))
require_manage = Depends(RequiresPermission(constants.PERM_MANAGE))
require_resume = Depends(RequiresPermission(constants.PERM_RESUME))

Tenant = Annotated[str, Depends(bind_admin)]

# The framework's view of the caller: user id, resolved permissions and roles.
Principal = Annotated[ResourcePrincipal, Depends(resource_principal)]


async def current_actor(principal: Principal) -> Actor:
    return Actor.of(principal)


CurrentActor = Annotated[Actor, Depends(current_actor)]
