"""Delivery log queries and manual redelivery service."""

from __future__ import annotations

import uuid

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_webhooks.core import constants
from sm_webhooks.core.errors import (
    WebhookDeliveryNotRedeliverableError,
    WebhookNotFoundError,
)
from sm_webhooks.delivery.kick import kick_after_commit
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint
from sm_webhooks.web.schemas import DeliveryDetailOut, DeliveryListOut, DeliveryOut

_REDELIVERABLE_STATUSES = frozenset({constants.STATUS_FAILED, constants.STATUS_DEAD})


def _to_out(row: WebhookDelivery, endpoint_name: str | None) -> DeliveryOut:
    return DeliveryOut(
        id=str(row.id),
        endpoint_id=str(row.endpoint_id),
        endpoint_name=endpoint_name,
        event_name=row.event_name,
        event_id=row.event_id,
        status=row.status,
        attempts=row.attempts,
        next_attempt_at=row.next_attempt_at,
        http_status=row.http_status,
        error_code=row.error_code,
        response_snippet=row.response_snippet,
        delivered_at=row.delivered_at,
        created_at=row.created_at,
    )


async def list_deliveries(
    db: AsyncSession,
    *,
    endpoint_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = constants.DEFAULT_DELIVERY_LIMIT,
    offset: int = 0,
) -> DeliveryListOut:
    capped_limit = max(1, min(limit, constants.MAX_DELIVERY_LIMIT))
    capped_offset = max(0, offset)

    filters = []
    if endpoint_id is not None:
        filters.append(col(WebhookDelivery.endpoint_id) == endpoint_id)
    if status is not None and status in constants.DELIVERY_STATUSES:
        filters.append(col(WebhookDelivery.status) == status)

    count_stmt = select(func.count()).select_from(WebhookDelivery).where(*filters)
    total = int((await db.execute(count_stmt)).scalar_one() or 0)

    stmt = (
        select(WebhookDelivery, col(WebhookEndpoint.name))
        .outerjoin(WebhookEndpoint, col(WebhookDelivery.endpoint_id) == col(WebhookEndpoint.id))
        .where(*filters)
        .order_by(col(WebhookDelivery.created_at).desc(), col(WebhookDelivery.id).desc())
        .limit(capped_limit)
        .offset(capped_offset)
    )
    rows = (await db.execute(stmt)).all()
    items = [_to_out(delivery, ep_name) for delivery, ep_name in rows]
    return DeliveryListOut(items=items, total=total)


async def get_delivery(db: AsyncSession, delivery_id: uuid.UUID) -> DeliveryDetailOut:
    row = await db.get(WebhookDelivery, delivery_id)
    if row is None:
        raise WebhookNotFoundError(str(delivery_id))
    ep = await db.get(WebhookEndpoint, row.endpoint_id)
    base = _to_out(row, ep.name if ep is not None else None)
    return DeliveryDetailOut(**base.model_dump(), payload=dict(row.payload or {}))


async def redeliver(db: AsyncSession, delivery_id: uuid.UUID) -> DeliveryOut:
    now = utcnow()
    claim_stmt = (
        update(WebhookDelivery)
        .where(col(WebhookDelivery.id) == delivery_id)
        .where(col(WebhookDelivery.status).in_(_REDELIVERABLE_STATUSES))
        .values(
            status=constants.STATUS_PENDING,
            attempts=0,
            next_attempt_at=now,
            error_code=None,
            http_status=None,
            response_snippet=None,
        )
        .returning(col(WebhookDelivery.id))
    )
    updated_id = (await db.execute(claim_stmt)).scalar_one_or_none()
    if updated_id is None:
        existing = await db.get(WebhookDelivery, delivery_id)
        if existing is None:
            raise WebhookNotFoundError(str(delivery_id))
        raise WebhookDeliveryNotRedeliverableError(constants.NOT_REDELIVERABLE_DETAIL)
    row = await db.get(WebhookDelivery, delivery_id, populate_existing=True)
    assert row is not None
    ep = await db.get(WebhookEndpoint, row.endpoint_id)
    await db.flush()
    kick_after_commit(db)
    return _to_out(row, ep.name if ep is not None else None)
