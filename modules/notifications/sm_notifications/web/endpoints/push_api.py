"""``/api/notifications/push/...``: Web Push configuration and device subscriptions.

Write routes have CSRF enforced on ``write_router`` by ``module.register_routes``.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_notifications.core import constants
from sm_notifications.core.settings import current_settings, push_configured
from sm_notifications.preferences import push_service
from sm_notifications.web.endpoints.deps import Tenant, UserId

read_router = APIRouter(prefix=constants.PUSH_API_PREFIX)
write_router = APIRouter(prefix=constants.PUSH_API_PREFIX)


class PushKeysBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p256dh: str = Field(min_length=1, max_length=constants.PUSH_KEY_LEN)
    auth: str = Field(min_length=1, max_length=constants.PUSH_KEY_LEN)


class PushSubscribeBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    endpoint: str = Field(min_length=1, max_length=constants.PUSH_ENDPOINT_LEN)
    keys: PushKeysBody
    user_agent: str | None = Field(default=None, max_length=constants.PUSH_UA_LEN)


class PushUnsubscribeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=1, max_length=constants.PUSH_ENDPOINT_LEN)


@read_router.get("/config")
async def get_push_config(
    tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    settings = current_settings()
    available = push_configured(settings)
    count = await push_service.count_for_user(db, user_id)
    return {
        "push_available": available,
        "vapid_public_key": settings.vapid_public_key.strip() if available else "",
        "subscriptions_count": count,
    }


@read_router.get("/subscriptions")
async def list_push_subscriptions(
    tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    items = await push_service.list_for_user(db, user_id)
    return {"items": items}


@write_router.post("/subscriptions", status_code=status.HTTP_201_CREATED)
async def create_push_subscription(
    body: PushSubscribeBody,
    request: Request,
    tenant: Tenant,
    user_id: UserId,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    user_agent = body.user_agent or request.headers.get("user-agent")
    try:
        return await push_service.upsert_subscription(
            db,
            user_id,
            endpoint=body.endpoint,
            p256dh=body.keys.p256dh,
            auth=body.keys.auth,
            user_agent=user_agent,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except push_service.PushSubscriptionLimitError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@write_router.delete("/subscriptions")
async def delete_push_subscription_by_endpoint(
    body: PushUnsubscribeBody,
    tenant: Tenant,
    user_id: UserId,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    removed = await push_service.delete_by_endpoint(db, user_id, body.endpoint)
    return {"removed": removed}


@write_router.delete("/subscriptions/{subscription_id}")
async def delete_push_subscription_by_id(
    subscription_id: uuid.UUID,
    tenant: Tenant,
    user_id: UserId,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    removed = await push_service.delete_by_id(db, user_id, subscription_id)
    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=constants.NOT_FOUND_DETAIL
        )
    return {"removed": True}
