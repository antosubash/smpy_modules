"""Hourly Keila suppression sync: push pending unsubscribes and pull opt-outs/bounces."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

import httpx
from simple_module_db import finalize_session, mark_written
from simple_module_db.scoping.tenancy import all_tenants
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.core import constants, tenancy
from sm_newsletter.core.settings import NewsletterSettings
from sm_newsletter.core.suppression.store import suppress_many
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import resolve_keila_config
from sm_newsletter.keila.types import KeilaClientError
from sm_newsletter.models import KeilaConfig, Suppression

__all__ = ["PAGE_SIZE", "reconcile_keila"]

logger = logging.getLogger(__name__)

PAGE_SIZE = 200
SessionFactory = Callable[[], AsyncSession]

# SQLModel types a table class without `__table__`, which SQLAlchemy sets on it.
_KEILA_CFG = KeilaConfig.__table__  # ty: ignore[unresolved-attribute]  # pyright: ignore[reportAttributeAccessIssue]
_SUPPRESSION = Suppression.__table__  # ty: ignore[unresolved-attribute]  # pyright: ignore[reportAttributeAccessIssue]


def _default_base_url() -> str:
    try:
        from background_tasks import settings_for

        return settings_for(NewsletterSettings, constants.PACKAGE).keila_default_base_url
    except Exception:
        return ""


async def _enabled_tenants(session_factory: SessionFactory) -> list[str]:
    stmt = select(_KEILA_CFG.c.tenant_id).where(_KEILA_CFG.c.enabled.is_(True))
    with all_tenants():
        async with session_factory() as session:
            found = (await session.execute(tenancy.all_tenants(stmt))).scalars().all()
            await finalize_session(session)
    return [str(t) for t in found]


async def reconcile_keila(
    session_factory: SessionFactory,
    *,
    now: datetime,
    default_base_url: str | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, int]:
    """Push pending Keila unsubscribes and pull Keila opt-outs/unreachables."""
    base_url = _default_base_url() if default_base_url is None else default_base_url
    synced = suppressed_count = failed = 0
    for tenant in await _enabled_tenants(session_factory):
        with tenant_scope(tenant):
            try:
                t_synced, t_suppressed, t_failed = await _reconcile_tenant(
                    session_factory,
                    tenant,
                    base_url=base_url,
                    now=now,
                    http_transport=http_transport,
                )
            except Exception as exc:
                logger.warning(
                    "newsletter: keila reconcile failed for tenant %s (%s)",
                    tenant,
                    type(exc).__name__,
                )
                failed += 1
                continue
            synced += t_synced
            suppressed_count += t_suppressed
            failed += t_failed
    return {"synced": synced, "suppressed": suppressed_count, "failed": failed}


async def _reconcile_tenant(
    session_factory: SessionFactory,
    tenant: str,
    *,
    base_url: str,
    now: datetime,
    http_transport: httpx.AsyncBaseTransport | None,
) -> tuple[int, int, int]:
    async with session_factory() as session:
        cfg = await resolve_keila_config(session, tenant, base_url, refuse_plaintext=True)
        await finalize_session(session)
    if not (cfg.enabled and cfg.effective_base_url and cfg.api_key):
        return 0, 0, 0
    async with KeilaClient(
        cfg.effective_base_url, cfg.api_key, transport=http_transport
    ) as client:
        synced, push_failed = await _push_pending(session_factory, client, tenant, now)
        pulled_unsub = await _pull_status(
            session_factory,
            client,
            tenant,
            status="unsubscribed",
            reason=constants.REASON_UNSUBSCRIBED,
            list_type_key=constants.KEILA_LIST_KEY,
            now=now,
        )
        pulled_bounce = await _pull_status(
            session_factory,
            client,
            tenant,
            status="unreachable",
            reason=constants.REASON_HARD_BOUNCE,
            list_type_key="",
            now=now,
        )
    return synced, pulled_unsub + pulled_bounce, push_failed


async def _push_pending(
    session_factory: SessionFactory,
    client: KeilaClient,
    tenant: str,
    now: datetime,
) -> tuple[int, int]:
    stmt = select(_SUPPRESSION.c.id, _SUPPRESSION.c.keila_contact_id).where(
        _SUPPRESSION.c.tenant_id == tenant,
        _SUPPRESSION.c.list_type_key == constants.KEILA_LIST_KEY,
        _SUPPRESSION.c.keila_contact_id.is_not(None),
        _SUPPRESSION.c.keila_synced_at.is_(None),
    )
    async with session_factory() as session:
        pending = [(int(r[0]), str(r[1])) for r in (await session.execute(stmt)).all()]
        await finalize_session(session)
    synced = failed = 0
    for supp_id, contact_id in pending:
        try:
            await client.update_contact_status(contact_id, "unsubscribed")
        except KeilaClientError as exc:
            if exc.status_code != 404:
                logger.warning(
                    "newsletter: keila unsubscribe retry failed for tenant %s (%s)",
                    tenant,
                    type(exc).__name__,
                )
                failed += 1
                continue
        async with session_factory() as session:
            await session.execute(
                update(_SUPPRESSION)
                .where(_SUPPRESSION.c.id == supp_id, _SUPPRESSION.c.tenant_id == tenant)
                .values(keila_synced_at=now)
            )
            mark_written(session)
            await finalize_session(session)
        synced += 1
    return synced, failed


async def _pull_status(
    session_factory: SessionFactory,
    client: KeilaClient,
    tenant: str,
    *,
    status: str,
    reason: str,
    list_type_key: str,
    now: datetime,
) -> int:
    inserted = 0
    batch: list[str] = []
    async for contact in client.iter_contacts(filter_obj={"status": status}, page_size=PAGE_SIZE):
        if contact.email.strip():
            batch.append(contact.email)
        if len(batch) >= PAGE_SIZE:
            inserted += await _write_suppressions(
                session_factory, tenant, batch, reason, list_type_key, now
            )
            batch = []
    if batch:
        inserted += await _write_suppressions(
            session_factory, tenant, batch, reason, list_type_key, now
        )
    return inserted


async def _write_suppressions(
    session_factory: SessionFactory,
    tenant: str,
    emails: list[str],
    reason: str,
    list_type_key: str,
    now: datetime,
) -> int:
    async with session_factory() as session:
        count = await suppress_many(
            session,
            tenant_id=tenant,
            emails=emails,
            reason=reason,
            source=constants.SOURCE_KEILA_RECONCILE,
            list_type_key=list_type_key,
            refresh=False,
            now=now,
        )
        await finalize_session(session)
    return count
