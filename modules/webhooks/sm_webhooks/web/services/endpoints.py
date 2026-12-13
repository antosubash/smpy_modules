"""CRUD, secret rotation, and test dispatch services for ``WebhookEndpoint``."""

from __future__ import annotations

import uuid
from datetime import timedelta

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_webhooks.contracts.emit import emit_event
from sm_webhooks.contracts.registry import all_events
from sm_webhooks.core import constants
from sm_webhooks.core.errors import (
    WebhookNotFoundError,
    WebhooksKeyUnreadableError,
    WebhookValidationError,
)
from sm_webhooks.core.sealed_secret import generate_signing_secret, seal_secret, unseal_secret
from sm_webhooks.core.settings import WebhooksSettings, get_services
from sm_webhooks.core.tenancy import bound_tenant
from sm_webhooks.core.validation import normalize_event_name
from sm_webhooks.delivery.url_safety import (
    Resolver,
    TransientDNSResolutionError,
    UnsafeURLError,
    resolve_webhook_target,
)
from sm_webhooks.models import WebhookEndpoint
from sm_webhooks.web.schemas import (
    EndpointCreate,
    EndpointCreateOut,
    EndpointOut,
    EndpointUpdate,
    EventTypeOut,
    RotateSecretOut,
    TestEventOut,
)


def list_event_types() -> list[EventTypeOut]:
    """Return all registered outbound webhook event types as API schemas."""
    return [
        EventTypeOut(
            name=spec.name,
            label_key=spec.label_key,
            description_key=spec.description_key,
        )
        for spec in all_events()
    ]


def _normalize_events(events: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in events:
        try:
            name = normalize_event_name(raw)
        except ValueError as exc:
            raise WebhookValidationError(
                f"Invalid event name: {raw!r}", code="invalid_event_name"
            ) from exc
        if name not in cleaned:
            cleaned.append(name)
    if not cleaned:
        raise WebhookValidationError("At least one event is required", code="events_required")
    return cleaned


def _serialize_endpoint(ep: WebhookEndpoint) -> EndpointOut:
    now = utcnow()
    has_prev = bool(
        ep.previous_signing_secret
        and ep.previous_secret_expires_at is not None
        and ep.previous_secret_expires_at > now
    )
    return EndpointOut(
        id=str(ep.id),
        name=ep.name,
        url=ep.url,
        events=list(ep.events or []),
        enabled=ep.enabled,
        consecutive_failures=ep.consecutive_failures,
        disabled_reason=ep.disabled_reason,
        has_previous_secret=has_prev,
        previous_secret_expires_at=ep.previous_secret_expires_at if has_prev else None,
        created_at=ep.created_at,
        updated_at=ep.updated_at,
    )


async def _validate_url(
    url: str,
    *,
    settings: WebhooksSettings,
    resolver: Resolver | None = None,
) -> str:
    cleaned = url.strip()
    try:
        await resolve_webhook_target(
            cleaned,
            allow_http_localhost=settings.allow_http_localhost,
            resolver=resolver,
        )
    except (UnsafeURLError, TransientDNSResolutionError) as exc:
        code = exc.code if isinstance(exc, UnsafeURLError) else constants.ERR_DNS_TRANSIENT
        raise WebhookValidationError(f"Unsafe webhook URL ({code})", code=code) from exc
    return cleaned


async def list_endpoints(db: AsyncSession) -> list[EndpointOut]:
    stmt = select(WebhookEndpoint).order_by(col(WebhookEndpoint.created_at).desc())
    rows = (await db.execute(stmt)).scalars().all()
    return [_serialize_endpoint(ep) for ep in rows]


async def get_endpoint(db: AsyncSession, endpoint_id: uuid.UUID) -> WebhookEndpoint:
    ep = await db.get(WebhookEndpoint, endpoint_id)
    if ep is None:
        raise WebhookNotFoundError(str(endpoint_id))
    return ep


async def _lock_tenant_endpoints(db: AsyncSession) -> None:
    bind = getattr(db, "bind", None)
    dialect = getattr(bind, "dialect", None)
    if getattr(dialect, "name", "") != "postgresql":
        return
    tenant_id = bound_tenant()
    lock_key = f"{constants.LOCK_NAMESPACE_ENDPOINTS}:{tenant_id}"
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": lock_key})


async def create_endpoint(
    db: AsyncSession,
    body: EndpointCreate,
    *,
    created_by: str | None = None,
    settings: WebhooksSettings | None = None,
    resolver: Resolver | None = None,
) -> EndpointCreateOut:
    cfg = settings or get_services().settings
    name = body.name.strip()
    if not name:
        raise WebhookValidationError("Name is required", code="name_required")
    url = await _validate_url(body.url, settings=cfg, resolver=resolver)
    events = _normalize_events(body.events)

    await _lock_tenant_endpoints(db)
    count_stmt = select(func.count()).select_from(WebhookEndpoint)
    existing_count = int((await db.execute(count_stmt)).scalar_one() or 0)
    if existing_count >= constants.MAX_ENDPOINTS_PER_TENANT:
        raise WebhookValidationError(
            f"Maximum of {constants.MAX_ENDPOINTS_PER_TENANT} webhook endpoints reached",
            code="endpoint_limit_reached",
        )

    plaintext_secret = generate_signing_secret()
    sealed = seal_secret(plaintext_secret)
    now = utcnow()
    ep = WebhookEndpoint(
        name=name,
        url=url,
        events=events,
        signing_secret=sealed,
        enabled=body.enabled,
        created_by=created_by,
        created_at=now,
        updated_at=now,
    )
    db.add(ep)
    await db.flush()
    out = _serialize_endpoint(ep)
    return EndpointCreateOut(**out.model_dump(), signing_secret=plaintext_secret)


async def update_endpoint(
    db: AsyncSession,
    endpoint_id: uuid.UUID,
    body: EndpointUpdate,
    *,
    settings: WebhooksSettings | None = None,
    resolver: Resolver | None = None,
) -> EndpointOut:
    cfg = settings or get_services().settings
    ep = await get_endpoint(db, endpoint_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise WebhookValidationError("Name is required", code="name_required")
        ep.name = name
    if body.url is not None:
        ep.url = await _validate_url(body.url, settings=cfg, resolver=resolver)
    if body.events is not None:
        ep.events = _normalize_events(body.events)
    if body.enabled is not None:
        was_disabled = not ep.enabled
        ep.enabled = body.enabled
        if body.enabled and was_disabled:
            ep.consecutive_failures = 0
            ep.disabled_reason = None
    ep.updated_at = utcnow()
    await db.flush()
    return _serialize_endpoint(ep)


async def delete_endpoint(db: AsyncSession, endpoint_id: uuid.UUID) -> None:
    ep = await get_endpoint(db, endpoint_id)
    await db.delete(ep)
    await db.flush()


async def rotate_secret(
    db: AsyncSession,
    endpoint_id: uuid.UUID,
    *,
    settings: WebhooksSettings | None = None,
) -> RotateSecretOut:
    cfg = settings or get_services().settings
    ep = await get_endpoint(db, endpoint_id)
    now = utcnow()
    plaintext_secret = generate_signing_secret()
    keep_previous = False
    if cfg.secret_rotation_grace_hours > 0 and ep.signing_secret:
        try:
            unseal_secret(ep.signing_secret, field="signing_secret")
            keep_previous = True
        except WebhooksKeyUnreadableError:
            keep_previous = False
    if keep_previous:
        ep.previous_signing_secret = ep.signing_secret
        ep.previous_secret_expires_at = now + timedelta(hours=cfg.secret_rotation_grace_hours)
    else:
        ep.previous_signing_secret = None
        ep.previous_secret_expires_at = None
    ep.signing_secret = seal_secret(plaintext_secret)
    ep.updated_at = now
    await db.flush()
    return RotateSecretOut(
        id=str(ep.id),
        signing_secret=plaintext_secret,
        previous_secret_expires_at=ep.previous_secret_expires_at,
    )


async def send_test_event(db: AsyncSession, endpoint_id: uuid.UUID) -> TestEventOut:
    ep = await get_endpoint(db, endpoint_id)
    if not ep.enabled:
        raise WebhookValidationError(
            "Endpoint must be enabled to send a test event", code="endpoint_disabled"
        )
    event_id = str(uuid.uuid4())
    payload = {
        "event": constants.EVENT_TEST,
        "event_id": event_id,
        "endpoint_id": str(ep.id),
        "timestamp": utcnow().isoformat(),
    }
    ids = await emit_event(
        db,
        constants.EVENT_TEST,
        payload,
        event_id=event_id,
        endpoint_id=ep.id,
    )
    if not ids:
        raise WebhookValidationError("Could not enqueue test delivery", code="enqueue_failed")
    return TestEventOut(
        delivery_id=str(ids[0]),
        event_id=event_id,
        event_name=constants.EVENT_TEST,
    )
