"""Admin delivery dashboard JSON API (status counts, recent failures, retry)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_notifications.core import constants
from sm_notifications.delivery.dashboard import (
    DeliveryNotFailedError,
    DeliveryNotFoundError,
    delivery_dashboard,
    retry_delivery,
)
from sm_notifications.web.endpoints.deps import Tenant, can_retry, require_manage, require_view

read_router = APIRouter(
    prefix=constants.ADMIN_API_DELIVERIES_PREFIX,
    dependencies=[require_view],
)
write_router = APIRouter(
    prefix=constants.ADMIN_API_DELIVERIES_PREFIX,
    dependencies=[require_manage],
)


@read_router.get("")
async def get_deliveries(
    request: Request,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    data = await delivery_dashboard(db)
    return {**data, "can_retry": await can_retry(request)}


@write_router.post("/{delivery_id}/retry")
async def retry_failed_delivery(
    delivery_id: str,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    try:
        parsed = uuid.UUID(delivery_id)
    except ValueError:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL) from None
    try:
        await retry_delivery(db, parsed)
    except DeliveryNotFoundError:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL) from None
    except DeliveryNotFailedError:
        raise HTTPException(status_code=409, detail=constants.NOT_FAILED_DETAIL) from None
    return {"id": str(parsed), "status": constants.STATUS_PENDING}
