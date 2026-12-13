"""Admin JSON API for webhook endpoints, secret rotation, test events, and delivery logs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_webhooks.core import constants
from sm_webhooks.core.errors import WebhookNotFoundError
from sm_webhooks.core.settings import get_app_services
from sm_webhooks.web.endpoints.deps import Tenant, actor_user_id, require_manage, require_view
from sm_webhooks.web.schemas import (
    DeliveryDetailOut,
    DeliveryListOut,
    DeliveryOut,
    EndpointCreate,
    EndpointCreateOut,
    EndpointOut,
    EndpointUpdate,
    EventTypeOut,
    RotateSecretOut,
    TestEventOut,
)
from sm_webhooks.web.services import deliveries as delivery_svc
from sm_webhooks.web.services import endpoints as endpoint_svc

read_router = APIRouter(dependencies=[require_view])
write_router = APIRouter(dependencies=[require_manage])


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise WebhookNotFoundError(raw) from None


@read_router.get("/events", response_model=list[EventTypeOut])
async def list_event_types(tenant: Tenant) -> list[EventTypeOut]:
    return endpoint_svc.list_event_types()


@read_router.get("/endpoints", response_model=list[EndpointOut])
async def list_endpoints(
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> list[EndpointOut]:
    return await endpoint_svc.list_endpoints(db)


@write_router.post("/endpoints", response_model=EndpointCreateOut, status_code=201)
async def create_endpoint(
    body: EndpointCreate,
    request: Request,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> EndpointCreateOut:
    services = get_app_services(request.app)
    return await endpoint_svc.create_endpoint(
        db,
        body,
        created_by=actor_user_id(request),
        settings=services.settings,
    )


@write_router.patch("/endpoints/{endpoint_id}", response_model=EndpointOut)
async def update_endpoint(
    endpoint_id: str,
    body: EndpointUpdate,
    request: Request,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> EndpointOut:
    parsed = _parse_uuid(endpoint_id)
    services = get_app_services(request.app)
    return await endpoint_svc.update_endpoint(db, parsed, body, settings=services.settings)


@write_router.delete("/endpoints/{endpoint_id}", status_code=204, response_class=Response)
async def delete_endpoint(
    endpoint_id: str,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> Response:
    await endpoint_svc.delete_endpoint(db, _parse_uuid(endpoint_id))
    return Response(status_code=204)


@write_router.post("/endpoints/{endpoint_id}/rotate-secret", response_model=RotateSecretOut)
async def rotate_endpoint_secret(
    endpoint_id: str,
    request: Request,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> RotateSecretOut:
    services = get_app_services(request.app)
    return await endpoint_svc.rotate_secret(
        db, _parse_uuid(endpoint_id), settings=services.settings
    )


@write_router.post("/endpoints/{endpoint_id}/test", response_model=TestEventOut)
async def send_test_event(
    endpoint_id: str,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> TestEventOut:
    return await endpoint_svc.send_test_event(db, _parse_uuid(endpoint_id))


@read_router.get("/deliveries", response_model=DeliveryListOut)
async def list_deliveries(
    tenant: Tenant,
    endpoint_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(
        default=constants.DEFAULT_DELIVERY_LIMIT, ge=1, le=constants.MAX_DELIVERY_LIMIT
    ),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> DeliveryListOut:
    parsed_ep = _parse_uuid(endpoint_id) if endpoint_id else None
    return await delivery_svc.list_deliveries(
        db, endpoint_id=parsed_ep, status=status, limit=limit, offset=offset
    )


@read_router.get("/deliveries/{delivery_id}", response_model=DeliveryDetailOut)
async def get_delivery(
    delivery_id: str,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> DeliveryDetailOut:
    return await delivery_svc.get_delivery(db, _parse_uuid(delivery_id))


@write_router.post("/deliveries/{delivery_id}/redeliver", response_model=DeliveryOut)
async def redeliver(
    delivery_id: str,
    tenant: Tenant,
    db: AsyncSession = Depends(get_db),
) -> DeliveryOut:
    return await delivery_svc.redeliver(db, _parse_uuid(delivery_id))
