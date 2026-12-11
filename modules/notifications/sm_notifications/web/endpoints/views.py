"""The Inertia pages: the inbox and the preferences form."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from simple_module_db.engine.deps import get_db
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sm_notifications.core import constants
from sm_notifications.inbox import queries
from sm_notifications.web.endpoints.deps import Tenant, UserId
from sm_notifications.web.endpoints.inbox_api import page

router = APIRouter()


@router.get("/", response_model=None)
async def inbox_page(
    inertia: InertiaDep, tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> InertiaResponse:
    props = {
        "notifications": await page(db, user_id, False, None),
        "unread": await queries.unread(db, user_id),
        "user_id": user_id,
    }
    return await inertia.render(constants.PAGE_INBOX, props)


@router.get("/preferences", response_model=None)
async def preferences_page(inertia: InertiaDep, tenant: Tenant, user_id: UserId) -> InertiaResponse:
    return await inertia.render(constants.PAGE_PREFERENCES, {})
