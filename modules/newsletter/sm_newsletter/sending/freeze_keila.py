"""Freeze a Keila campaign's audience into send rows via Keila API v1."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

import httpx
from simple_module_db import finalize_session

from sm_newsletter.core import constants
from sm_newsletter.core.errors import KeilaAuthError, KeilaUnavailable, SmtpPasswordUnreadable
from sm_newsletter.core.suppression import normalise_email, suppressed
from sm_newsletter.core.upsert import insert_ignore
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import ResolvedKeilaConfig, resolve_keila_config
from sm_newsletter.keila.types import (
    KeilaClientError,
    KeilaContact,
    KeilaHttpUnavailable,
    PlaintextKeilaKey,
)
from sm_newsletter.models import Send
from sm_newsletter.sending.freeze_fence import (
    FreezeClaim,
    SessionFactory,
    hold_freeze,
    pause_unavailable,
)
from sm_newsletter.sending.freeze_pages import PAGE, QUEUED, SUPPRESSED

__all__ = ["merge_active_filter", "write_keila_pages"]

logger = logging.getLogger(__name__)

# SQLModel types a table class without `__table__`, which SQLAlchemy sets on it.
_SEND = Send.__table__  # ty: ignore[unresolved-attribute]  # pyright: ignore[reportAttributeAccessIssue]


def merge_active_filter(audience_filters: Sequence[str]) -> dict[str, Any]:
    """Merge the campaign's frozen Keila segment filter with ``status == active``."""
    active: dict[str, Any] = {"status": "active"}
    if not audience_filters:
        return active
    raw = audience_filters[0].strip()
    if not raw:
        return active
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ValueError("Keila segment filter is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Keila segment filter must be a JSON object")
    if not parsed:
        return active
    if "status" in parsed:
        return {"$and": [active, parsed]}
    return {**parsed, **active}


async def _pause(
    factory: SessionFactory,
    tenant_id: str,
    campaign_id: int,
    claim: FreezeClaim,
    now: datetime,
    code: str,
    *,
    detail: str = "",
) -> None:
    async with factory() as session:
        await pause_unavailable(session, tenant_id, campaign_id, claim, now, code, detail=detail)
        await finalize_session(session)


async def _load_config(
    factory: SessionFactory,
    tenant_id: str,
    campaign_id: int,
    claim: FreezeClaim,
    now: datetime,
    default_base_url: str,
) -> ResolvedKeilaConfig | None:
    async with factory() as session:
        try:
            cfg = await resolve_keila_config(
                session, tenant_id, default_base_url, refuse_plaintext=True
            )
        except (PlaintextKeilaKey, SmtpPasswordUnreadable):
            await pause_unavailable(
                session, tenant_id, campaign_id, claim, now, constants.PAUSE_KEILA_AUTH
            )
            await finalize_session(session)
            return None
        if not cfg.is_ready:
            await pause_unavailable(
                session, tenant_id, campaign_id, claim, now, constants.PAUSE_KEILA_UNAVAILABLE
            )
            await finalize_session(session)
            return None
        await finalize_session(session)
    return cfg


async def _write_batch(
    factory: SessionFactory,
    tenant_id: str,
    campaign_id: int,
    claim: FreezeClaim,
    contacts: list[KeilaContact],
    clock: Callable[[], datetime],
) -> bool:
    valid = [c for c in contacts if 0 < len(c.email.strip()) <= constants.MAX_EMAIL_LEN]
    async with factory() as session:
        blocked = await suppressed(session, tenant_id=tenant_id, emails=[c.email for c in valid])
        if not await hold_freeze(
            session, claim, tenant_id=tenant_id, campaign_id=campaign_id, now=clock()
        ):
            await session.rollback()
            return False
        rows: list[dict[str, Any]] = [
            {
                "tenant_id": tenant_id,
                "campaign_id": campaign_id,
                "record_uuid": c.id,
                "email": c.email.strip(),
                "first_name": (c.first_name or "")[: constants.MAX_FIRST_NAME_LEN] or None,
                "status": SUPPRESSED if normalise_email(c.email) in blocked else QUEUED,
                "freeze_gen": claim.gen,
            }
            for c in valid
        ]
        if rows:
            await insert_ignore(
                session, _SEND, rows, conflict=["tenant_id", "campaign_id", "record_uuid"]
            )
        await finalize_session(session)
    return True


async def write_keila_pages(
    factory: SessionFactory,
    tenant_id: str,
    campaign_id: int,
    claim: FreezeClaim,
    *,
    now: datetime,
    clock: Callable[[], datetime],
    default_base_url: str = "",
    page_size: int = PAGE,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    """Page through Keila contacts and write send rows under ``claim``."""
    cfg = await _load_config(factory, tenant_id, campaign_id, claim, now, default_base_url)
    if cfg is None:
        return False
    try:
        merged_filter = merge_active_filter(claim.audience_filters)
    except ValueError as exc:
        await _pause(
            factory,
            tenant_id,
            campaign_id,
            claim,
            now,
            constants.PAUSE_AUDIENCE_UNAVAILABLE,
            detail=str(exc),
        )
        return False
    batch: list[KeilaContact] = []
    try:
        async with KeilaClient(
            cfg.effective_base_url, cfg.api_key, transport=http_transport
        ) as client:
            async for contact in client.iter_contacts(
                filter_obj=merged_filter, page_size=page_size
            ):
                batch.append(contact)
                if len(batch) >= page_size:
                    if not await _write_batch(factory, tenant_id, campaign_id, claim, batch, clock):
                        return False
                    batch = []
    except KeilaAuthError:
        await _pause(factory, tenant_id, campaign_id, claim, now, constants.PAUSE_KEILA_AUTH)
        return False
    except KeilaClientError as exc:
        await _pause(
            factory,
            tenant_id,
            campaign_id,
            claim,
            now,
            constants.PAUSE_AUDIENCE_UNAVAILABLE,
            detail=exc.detail,
        )
        return False
    except (KeilaHttpUnavailable, KeilaUnavailable) as exc:
        logger.warning(
            "newsletter: keila freeze deferred for campaign %s of %s (%s)",
            campaign_id,
            tenant_id,
            type(exc).__name__,
        )
        return False
    if not batch:
        return True
    return await _write_batch(factory, tenant_id, campaign_id, claim, batch, clock)
