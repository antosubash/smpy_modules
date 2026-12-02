"""Keila-aware dispatch helpers: per-tenant session pool and cross-tenant queries."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AsyncExitStack
from datetime import datetime

import httpx
from simple_module_db import finalize_session
from simple_module_db.scoping.tenancy import all_tenants
from sqlalchemy import or_, select

from sm_newsletter.campaigns.lifecycle import SENDING
from sm_newsletter.core import constants, tenancy
from sm_newsletter.core.errors import (
    KeilaAuthError,
    KeilaNotConfigured,
    KeilaUnavailable,
    SmtpPasswordUnreadable,
)
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.keila.config import resolve_keila_config
from sm_newsletter.keila.types import PlaintextKeilaKey
from sm_newsletter.models import Campaign, Send
from sm_newsletter.sending import rows
from sm_newsletter.sending.classify import Verdict
from sm_newsletter.sending.ledger import SessionFactory
from sm_newsletter.sending.transport import TransportSession
from sm_newsletter.sending.transport.keila import KeilaTransport
from sm_newsletter.sending.upkeep import tenant_pairs

__all__ = [
    "KeilaSessionPool",
    "due_kinds",
    "handle_keila_verdict",
    "pause_tenant_keila_sending",
    "sending_campaigns_with_list",
]

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]
_CAMPAIGN = Campaign.__table__  # ty: ignore[unresolved-attribute]  # pyright: ignore[reportAttributeAccessIssue]
_SEND = Send.__table__  # ty: ignore[unresolved-attribute]  # pyright: ignore[reportAttributeAccessIssue]


async def due_kinds(factory: SessionFactory, *, now: datetime) -> tuple[bool, bool]:
    """Return ``(has_non_keila_due, has_keila_due)`` across all tenants."""
    stmt = (
        select(_CAMPAIGN.c.list_type_key)
        .join(
            _SEND,
            (_CAMPAIGN.c.tenant_id == _SEND.c.tenant_id) & (_CAMPAIGN.c.id == _SEND.c.campaign_id),
        )
        .where(
            _CAMPAIGN.c.status == SENDING,
            _SEND.c.status == rows.QUEUED,
            or_(_SEND.c.retry_at.is_(None), _SEND.c.retry_at <= now),
        )
        .distinct()
    )
    with all_tenants():
        async with factory() as session:
            keys = {str(k) for k in (await session.execute(tenancy.all_tenants(stmt))).scalars()}
            await finalize_session(session)
    has_keila = constants.KEILA_LIST_KEY in keys
    has_non_keila = bool(keys - {constants.KEILA_LIST_KEY})
    return has_non_keila, has_keila


async def sending_campaigns_with_list(factory: SessionFactory) -> list[tuple[str, int, str]]:
    """Every tenant's ``sending`` campaigns with ``list_type_key``, oldest started first."""
    stmt = (
        select(_CAMPAIGN.c.tenant_id, _CAMPAIGN.c.id, _CAMPAIGN.c.list_type_key)
        .where(_CAMPAIGN.c.status == SENDING)
        .order_by(_CAMPAIGN.c.started_at, _CAMPAIGN.c.id)
    )
    with all_tenants():
        async with factory() as session:
            found = (await session.execute(tenancy.all_tenants(stmt))).all()
            await finalize_session(session)
    return [(str(tenant), int(cid), str(list_key)) for tenant, cid, list_key in found]


async def pause_tenant_keila_sending(
    factory: SessionFactory,
    *,
    tenant_id: str,
    code: str,
    detail: str = "",
    now: datetime,
) -> int:
    """Pause only ``tenant_id``'s ``sending`` Keila campaigns; how many moved."""
    stmt = (
        select(_CAMPAIGN.c.tenant_id, _CAMPAIGN.c.id)
        .where(
            _CAMPAIGN.c.tenant_id == tenant_id,
            _CAMPAIGN.c.status == SENDING,
            _CAMPAIGN.c.list_type_key == constants.KEILA_LIST_KEY,
        )
        .order_by(_CAMPAIGN.c.id)
    )
    pairs = await tenant_pairs(factory, stmt)
    paused = 0
    for tenant, campaign_id in pairs:
        with tenant_scope(tenant):
            async with factory() as session:
                moved = await rows.pause_campaign(
                    session,
                    tenant_id=tenant,
                    campaign_id=campaign_id,
                    code=code,
                    detail=detail,
                    now=now,
                )
                await finalize_session(session)
        paused += int(moved)
    return paused


class KeilaSessionPool:
    """Lazily opens and caches one :class:`KeilaTransport` session per tenant per tick."""

    def __init__(
        self,
        factory: SessionFactory,
        stack: AsyncExitStack,
        *,
        default_base_url: str,
        clock: Clock,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._factory = factory
        self._stack = stack
        self._default_base_url = default_base_url
        self._clock = clock
        self._http_transport = http_transport
        self._sessions: dict[str, TransportSession] = {}
        self._failed: set[str] = set()

    def mark_failed(self, tenant_id: str) -> None:
        self._failed.add(tenant_id)

    async def get(self, tenant_id: str) -> tuple[TransportSession | None, int]:
        """Return ``(session, paused_count)`` for ``tenant_id``."""
        if tenant_id in self._failed:
            return None, 0
        if tenant_id in self._sessions:
            return self._sessions[tenant_id], 0
        try:
            with tenant_scope(tenant_id):
                async with self._factory() as session:
                    cfg = await resolve_keila_config(
                        session, tenant_id, self._default_base_url, refuse_plaintext=True
                    )
                    await finalize_session(session)
        except (PlaintextKeilaKey, SmtpPasswordUnreadable):
            self._failed.add(tenant_id)
            paused = await pause_tenant_keila_sending(
                self._factory,
                tenant_id=tenant_id,
                code=constants.PAUSE_KEILA_AUTH,
                now=self._clock(),
            )
            return None, paused
        if not cfg.is_ready:
            self._failed.add(tenant_id)
            paused = await pause_tenant_keila_sending(
                self._factory,
                tenant_id=tenant_id,
                code=constants.PAUSE_KEILA_UNAVAILABLE,
                now=self._clock(),
            )
            return None, paused
        try:
            transport = KeilaTransport.from_config(cfg, http_transport=self._http_transport)
            sess = await self._stack.enter_async_context(transport.session())
        except KeilaAuthError:
            self._failed.add(tenant_id)
            paused = await pause_tenant_keila_sending(
                self._factory,
                tenant_id=tenant_id,
                code=constants.PAUSE_KEILA_AUTH,
                now=self._clock(),
            )
            return None, paused
        except (KeilaNotConfigured, ValueError):
            self._failed.add(tenant_id)
            paused = await pause_tenant_keila_sending(
                self._factory,
                tenant_id=tenant_id,
                code=constants.PAUSE_KEILA_UNAVAILABLE,
                now=self._clock(),
            )
            return None, paused
        except KeilaUnavailable as exc:
            logger.warning(
                "newsletter: keila unavailable for tenant %s (%s)", tenant_id, type(exc).__name__
            )
            self._failed.add(tenant_id)
            return None, 0
        self._sessions[tenant_id] = sess
        return sess, 0


async def handle_keila_verdict(
    factory: SessionFactory,
    keila_pool: KeilaSessionPool,
    campaigns: list[tuple[str, int, str]],
    *,
    tenant: str,
    verdict: Verdict,
    clock: Clock,
) -> tuple[int, bool]:
    """Handle a Keila stop/pause verdict; returns ``(extra_paused, stop_slice)``."""
    if verdict.pause_code == constants.PAUSE_KEILA_AUTH:
        extra = await pause_tenant_keila_sending(
            factory, tenant_id=tenant, code=constants.PAUSE_KEILA_AUTH, now=clock()
        )
        keila_pool.mark_failed(tenant)
        campaigns[:] = [
            c for c in campaigns if not (c[0] == tenant and c[2] == constants.KEILA_LIST_KEY)
        ]
        return extra, False
    if verdict.stop_tick:
        keila_pool.mark_failed(tenant)
        campaigns[:] = [
            c for c in campaigns if not (c[0] == tenant and c[2] == constants.KEILA_LIST_KEY)
        ]
        return 0, not campaigns
    return 0, False
