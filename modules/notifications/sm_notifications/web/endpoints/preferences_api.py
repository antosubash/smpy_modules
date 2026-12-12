"""``GET``/``PUT /api/notifications/preferences``: the signed-in user's own settings.

CSRF is enforced on the router by ``module.register_routes``.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_notifications.contracts.kinds import all_kinds
from sm_notifications.core import constants
from sm_notifications.preferences import service
from sm_notifications.web.endpoints.deps import Tenant, UserId

router = APIRouter(prefix="/preferences")


class Channels(BaseModel):
    model_config = ConfigDict(extra="forbid")

    in_app: StrictBool
    email: StrictBool
    push: StrictBool | None = None


class KindChoice(BaseModel):
    """What the client may set; the other fields of a GET are read-only and ignored."""

    model_config = ConfigDict(extra="ignore")

    key: str = Field(max_length=constants.KIND_LEN)
    channels: Channels


class PreferencesBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email_mode: Literal["immediate", "daily", "off"]
    kinds: list[KindChoice] = Field(max_length=500)


@router.get("")
async def get_preferences(
    tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return await service.read(db, user_id)


@router.put("")
async def put_preferences(
    body: PreferencesBody,
    tenant: Tenant,
    user_id: UserId,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    known = {kind.key for kind in all_kinds()}
    unknown = sorted({k.key for k in body.kinds} - known)
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown notification kind: {unknown[0]}")
    choices = {k.key: k.channels.model_dump(exclude_none=True) for k in body.kinds}
    await service.write(db, user_id, body.email_mode, choices)
    return await service.read(db, user_id)
