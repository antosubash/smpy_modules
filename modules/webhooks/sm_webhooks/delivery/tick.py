"""Tenant-scoped webhook delivery tick: claim, sign, send, retry backoff, circuit breaker."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session, mark_written
from sqlalchemy import distinct, select, update
from sqlmodel import col

from sm_webhooks.core import constants
from sm_webhooks.core.errors import WebhooksKeyUnreadableError
from sm_webhooks.core.sealed_secret import unseal_secret
from sm_webhooks.core.settings import WebhooksSettings, settings_for_worker
from sm_webhooks.core.tenancy import all_tenants, tenant_scope, valid_tenant
from sm_webhooks.delivery.transport import SendOutcome, send_webhook
from sm_webhooks.delivery.url_safety import Resolver
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint

logger = logging.getLogger(__name__)
_DUE_STATUSES = (
    constants.STATUS_PENDING,
    constants.STATUS_FAILED,
    constants.STATUS_DELIVERING,
)


@dataclass
class TickStats:
    delivered: int = 0
    failed: int = 0
    dead: int = 0
    skipped: int = 0


def backoff_delay(attempt: int) -> timedelta:
    """Return exponential backoff delay for 1-based failed attempt number."""
    idx = min(max(attempt - 1, 0), len(constants.BACKOFF_MINUTES) - 1)
    return timedelta(minutes=constants.BACKOFF_MINUTES[idx])


async def _tenants_with_due(factory: Callable[[], Any], now: datetime) -> list[str]:
    async with factory() as session:
        stmt = all_tenants(
            select(distinct(col(WebhookDelivery.tenant_id)))
            .where(col(WebhookDelivery.status).in_(_DUE_STATUSES))
            .where(col(WebhookDelivery.next_attempt_at) <= now)
        )
        rows = (await session.execute(stmt)).scalars().all()
    return [t for t in rows if valid_tenant(t)]


def _is_postgres(session: Any) -> bool:
    bind = getattr(session, "bind", None)
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", "") == "postgresql"


async def _claim_due_ids(
    factory: Callable[[], Any], now: datetime, batch_size: int
) -> tuple[list[uuid.UUID], datetime]:
    lease_until = now + timedelta(minutes=constants.CLAIM_LEASE_MINUTES)
    async with factory() as session:
        stmt = (
            select(col(WebhookDelivery.id))
            .where(col(WebhookDelivery.status).in_(_DUE_STATUSES))
            .where(col(WebhookDelivery.next_attempt_at) <= now)
            .order_by(
                col(WebhookDelivery.next_attempt_at).asc(),
                col(WebhookDelivery.created_at).asc(),
                col(WebhookDelivery.id).asc(),
            )
            .limit(batch_size)
        )
        if _is_postgres(session):
            stmt = stmt.with_for_update(skip_locked=True)
        candidate_ids = (await session.execute(stmt)).scalars().all()
        if not candidate_ids:
            return [], lease_until
        claim_stmt = (
            update(WebhookDelivery)
            .where(col(WebhookDelivery.id).in_(candidate_ids))
            .where(col(WebhookDelivery.status).in_(_DUE_STATUSES))
            .where(col(WebhookDelivery.next_attempt_at) <= now)
            .values(status=constants.STATUS_DELIVERING, next_attempt_at=lease_until)
            .returning(col(WebhookDelivery.id))
        )
        claimed = list((await session.execute(claim_stmt)).scalars().all())
        if claimed:
            mark_written(session)
            await finalize_session(session)
    return claimed, lease_until


def _resolve_secrets(endpoint: WebhookEndpoint, now: datetime) -> tuple[str, str | None]:
    current = unseal_secret(endpoint.signing_secret, field="signing_secret")
    previous: str | None = None
    if (
        endpoint.previous_signing_secret
        and endpoint.previous_secret_expires_at is not None
        and endpoint.previous_secret_expires_at > now
    ):
        previous = unseal_secret(endpoint.previous_signing_secret, field="previous_signing_secret")
    return current, previous


def _apply_outcome(
    delivery: WebhookDelivery,
    endpoint: WebhookEndpoint,
    outcome: SendOutcome,
    now: datetime,
    cfg: WebhooksSettings,
    stats: TickStats,
) -> None:
    delivery.attempts += 1
    delivery.http_status = outcome.http_status
    delivery.response_snippet = outcome.response_snippet
    if outcome.delivered:
        delivery.status = constants.STATUS_DELIVERED
        delivery.error_code = None
        delivery.delivered_at = now
        endpoint.consecutive_failures = 0
        endpoint.updated_at = now
        stats.delivered += 1
        return

    delivery.error_code = outcome.error_code or constants.ERR_HTTP_STATUS
    if outcome.retryable and delivery.attempts < constants.MAX_ATTEMPTS:
        delivery.status = constants.STATUS_FAILED
        delivery.next_attempt_at = now + backoff_delay(delivery.attempts)
        stats.failed += 1
        return

    delivery.status = constants.STATUS_DEAD
    stats.dead += 1
    endpoint.consecutive_failures += 1
    endpoint.updated_at = now
    if endpoint.consecutive_failures >= cfg.max_consecutive_failures:
        endpoint.enabled = False
        endpoint.disabled_reason = constants.DISABLED_REASON_FAILURES


async def _process_one(
    factory: Callable[[], Any],
    delivery_id: uuid.UUID,
    *,
    lease_until: datetime,
    cfg: WebhooksSettings,
    clock: Callable[[], datetime],
    client: httpx.AsyncClient | None,
    resolver: Resolver | None,
    stats: TickStats,
) -> None:
    started_at = clock()
    async with factory() as session:
        delivery = await session.get(WebhookDelivery, delivery_id)
        if (
            delivery is None
            or delivery.status != constants.STATUS_DELIVERING
            or delivery.next_attempt_at != lease_until
        ):
            return
        endpoint = await session.get(WebhookEndpoint, delivery.endpoint_id)
        if endpoint is None or not endpoint.enabled:
            delivery.status = constants.STATUS_DEAD
            delivery.error_code = constants.ERR_ENDPOINT_DISABLED
            stats.skipped += 1
            await finalize_session(session)
            return
        try:
            secret, prev_secret = _resolve_secrets(endpoint, started_at)
        except WebhooksKeyUnreadableError:
            delivery.status = constants.STATUS_DEAD
            delivery.error_code = constants.ERR_SECRET_UNREADABLE
            endpoint.enabled = False
            endpoint.disabled_reason = constants.DISABLED_REASON_SECRET_UNREADABLE
            endpoint.updated_at = started_at
            stats.dead += 1
            await finalize_session(session)
            return
        url = endpoint.url
        endpoint_id = endpoint.id
        event_name = delivery.event_name
        event_id = delivery.event_id
        payload = delivery.payload

    outcome = await send_webhook(
        url=url,
        event_name=event_name,
        event_id=event_id,
        payload=payload,
        signing_secret=secret,
        previous_signing_secret=prev_secret,
        timeout=cfg.request_timeout_seconds,
        allow_http_localhost=cfg.allow_http_localhost,
        resolver=resolver,
        client=client,
    )

    finished_at = clock()
    async with factory() as session:
        # Lock endpoint before delivery to match ON DELETE CASCADE lock order.
        ep_stmt = select(WebhookEndpoint).where(col(WebhookEndpoint.id) == endpoint_id)
        if _is_postgres(session):
            ep_stmt = ep_stmt.with_for_update()
        endpoint = (await session.execute(ep_stmt)).scalar_one_or_none()
        if endpoint is None:
            return
        del_stmt = select(WebhookDelivery).where(col(WebhookDelivery.id) == delivery_id)
        if _is_postgres(session):
            del_stmt = del_stmt.with_for_update()
        delivery = (await session.execute(del_stmt)).scalar_one_or_none()
        if (
            delivery is None
            or delivery.status != constants.STATUS_DELIVERING
            or delivery.next_attempt_at != lease_until
        ):
            return
        _apply_outcome(delivery, endpoint, outcome, finished_at, cfg, stats)
        await finalize_session(session)


async def deliver_due(
    factory: Callable[[], Any],
    *,
    settings: WebhooksSettings | None = None,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
    batch_size: int = constants.DELIVERY_BATCH,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> TickStats:
    """Deliver due webhook rows across every tenant in bounded batches."""
    cfg = settings if settings is not None else settings_for_worker()
    stats = TickStats()
    if not cfg.enabled:
        return stats
    time_fn = clock or ((lambda: now) if now is not None else utcnow)
    reference = now if now is not None else time_fn()
    deadline = time.monotonic() + constants.BATCH_SECONDS
    tenants = await _tenants_with_due(factory, reference)
    for tenant_id in tenants:
        if time.monotonic() >= deadline:
            break
        with tenant_scope(tenant_id):
            ids, lease_until = await _claim_due_ids(factory, reference, batch_size)
            for delivery_id in ids:
                if time.monotonic() >= deadline:
                    break
                try:
                    await _process_one(
                        factory,
                        delivery_id,
                        lease_until=lease_until,
                        cfg=cfg,
                        clock=time_fn,
                        client=client,
                        resolver=resolver,
                        stats=stats,
                    )
                except Exception as exc:
                    logger.warning(
                        "webhooks: delivery %s processing failed (%s)",
                        delivery_id,
                        type(exc).__name__,
                    )
    return stats
