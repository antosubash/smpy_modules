"""Transactional webhook emission (``emit_event``)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_webhooks.core import constants
from sm_webhooks.core.errors import WebhookValidationError
from sm_webhooks.core.tenancy import bound_tenant, tenant_scope, valid_tenant
from sm_webhooks.delivery.kick import kick_after_commit
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint


def _validate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise WebhookValidationError(
            "webhook payload must be a JSON object", code="invalid_payload"
        )
    try:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WebhookValidationError(
            "webhook payload must be JSON-serializable", code="invalid_payload"
        ) from exc
    if len(raw) > constants.MAX_PAYLOAD_BYTES:
        raise WebhookValidationError(
            f"webhook payload exceeds {constants.MAX_PAYLOAD_BYTES} bytes",
            code="payload_too_large",
        )
    return payload


def _validate_event_name(event_name: str) -> str:
    cleaned = event_name.strip()
    if (
        not cleaned
        or len(cleaned) > constants.EVENT_NAME_LEN
        or constants.EVENT_WILDCARD in cleaned
        or constants.EVENT_NAME_SEP not in cleaned.strip(constants.EVENT_NAME_SEP)
    ):
        raise WebhookValidationError("invalid webhook event name", code="invalid_event_name")
    return cleaned


async def _emit_in_scope(
    db: AsyncSession,
    event_name: str,
    payload: dict[str, Any],
    *,
    event_id: str,
    endpoint_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    stmt = select(WebhookEndpoint).where(col(WebhookEndpoint.enabled).is_(True))
    if endpoint_id is not None:
        stmt = stmt.where(col(WebhookEndpoint.id) == endpoint_id)
    endpoints = list((await db.execute(stmt)).scalars().all())
    now = utcnow()
    created: list[uuid.UUID] = []
    for ep in endpoints:
        if endpoint_id is None and event_name not in (ep.events or []):
            continue
        delivery = WebhookDelivery(
            endpoint_id=ep.id,
            event_name=event_name,
            event_id=event_id,
            payload=payload,
            status=constants.STATUS_PENDING,
            attempts=0,
            next_attempt_at=now,
            created_at=now,
        )
        db.add(delivery)
        created.append(delivery.id)
    if created:
        await db.flush()
        kick_after_commit(db)
    return created


async def emit_event(
    db: AsyncSession,
    event_name: str,
    payload: dict[str, Any],
    *,
    event_id: str | None = None,
    tenant_id: str | None = None,
    endpoint_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    """Queue ``WebhookDelivery`` rows in ``db``'s current transaction and kick delivery on commit.

    Matches enabled endpoints subscribed to ``event_name`` (or the specific
    ``endpoint_id`` for test events). Returns the created delivery UUIDs.
    """
    cleaned_event = _validate_event_name(event_name)
    validated_payload = _validate_payload(payload)
    resolved_event_id = (event_id or str(uuid.uuid4())).strip()
    if not resolved_event_id or len(resolved_event_id) > constants.EVENT_ID_LEN:
        raise WebhookValidationError("invalid event_id", code="invalid_event_id")

    if tenant_id is not None:
        if not valid_tenant(tenant_id):
            raise WebhookValidationError("invalid tenant_id", code="invalid_tenant_id")
        with tenant_scope(tenant_id):
            return await _emit_in_scope(
                db,
                cleaned_event,
                validated_payload,
                event_id=resolved_event_id,
                endpoint_id=endpoint_id,
            )

    bound_tenant()  # fail closed if no tenant is bound
    return await _emit_in_scope(
        db,
        cleaned_event,
        validated_payload,
        event_id=resolved_event_id,
        endpoint_id=endpoint_id,
    )
