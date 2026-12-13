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
_DUE_STATUSES = (constants.STATUS_PENDING, constants.STATUS_FAILED)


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


async def _claim_due_ids(
    factory: Callable[[], Any], now: datetime, batch_size: int
) -> list[uuid.UUID]:
    lease_until = now + timedelta(minutes=constants.CLAIM_LEASE_MINUTES)
    async with factory() as session:
        stmt = (
            select(col(WebhookDelivery.id))
            .where(col(WebhookDelivery.status).in_(_DUE_STATUSES))
            .where(col(WebhookDelivery.next_attempt_at) <= now)
            .order_by(
                col(WebhookDelivery.next_attempt_at).asc(), col(WebhookDelivery.created_at).asc()
            )
            .limit(batch_size)
        )
        ids = list((await session.execute(stmt)).scalars().all())
        if not ids:
            return []
        claim_stmt = (
            update(WebhookDelivery)
            .where(col(WebhookDelivery.id).in_(ids))
            .where(col(WebhookDelivery.status).in_(_DUE_STATUSES))
            .where(col(WebhookDelivery.next_attempt_at) <= now)
            .values(next_attempt_at=lease_until)
        )
        await session.execute(claim_stmt)
        mark_written(session)
        await finalize_session(session)
    return ids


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
    cfg: WebhooksSettings,
    now: datetime,
    client: httpx.AsyncClient | None,
    resolver: Resolver | None,
    stats: TickStats,
) -> None:
    async with factory() as session:
        delivery = await session.get(WebhookDelivery, delivery_id)
        if delivery is None or delivery.status not in _DUE_STATUSES:
            return
        endpoint = await session.get(WebhookEndpoint, delivery.endpoint_id)
        if endpoint is None or not endpoint.enabled:
            delivery.status = constants.STATUS_DEAD
            delivery.error_code = constants.ERR_ENDPOINT_DISABLED
            stats.skipped += 1
            await finalize_session(session)
            return
        try:
            secret, prev_secret = _resolve_secrets(endpoint, now)
        except WebhooksKeyUnreadableError:
            delivery.status = constants.STATUS_DEAD
            delivery.error_code = constants.ERR_SECRET_UNREADABLE
            endpoint.enabled = False
            endpoint.disabled_reason = constants.DISABLED_REASON_SECRET_UNREADABLE
            endpoint.updated_at = now
            stats.dead += 1
            await finalize_session(session)
            return
        url = endpoint.url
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

    async with factory() as session:
        delivery = await session.get(WebhookDelivery, delivery_id)
        if delivery is None:
            return
        endpoint = await session.get(WebhookEndpoint, delivery.endpoint_id)
        if endpoint is None:
            return
        _apply_outcome(delivery, endpoint, outcome, now, cfg, stats)
        await finalize_session(session)


async def deliver_due(
    factory: Callable[[], Any],
    *,
    settings: WebhooksSettings | None = None,
    now: datetime | None = None,
    batch_size: int = constants.DELIVERY_BATCH,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> TickStats:
    """Deliver due webhook rows across every tenant in bounded batches."""
    cfg = settings or settings_for_worker()
    stats = TickStats()
    if not cfg.enabled:
        return stats
    reference = now or utcnow()
    deadline = time.monotonic() + constants.BATCH_SECONDS
    tenants = await _tenants_with_due(factory, reference)
    for tenant_id in tenants:
        if time.monotonic() >= deadline:
            break
        with tenant_scope(tenant_id):
            ids = await _claim_due_ids(factory, reference, batch_size)
            for delivery_id in ids:
                if time.monotonic() >= deadline:
                    break
                await _process_one(
                    factory,
                    delivery_id,
                    cfg=cfg,
                    now=reference,
                    client=client,
                    resolver=resolver,
                    stats=stats,
                )
    return stats
