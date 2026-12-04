"""Inertia view endpoints for ``sm_chat``."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse

from sm_chat.core import constants, tenancy

router = APIRouter(dependencies=[Depends(tenancy.bind_admin)])


@router.get(
    constants.VIEW_INDEX,
    response_model=None,
    dependencies=[Depends(RequiresPermission(constants.PERM_USE))],
)
async def chat_index(inertia: InertiaDep) -> InertiaResponse:
    """Render the dedicated ``/chat`` console workspace."""
    return await inertia.render(constants._PAGE_INDEX, {})
