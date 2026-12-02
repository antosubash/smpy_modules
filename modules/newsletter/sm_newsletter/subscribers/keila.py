"""Keila subscriber browse, detail lookup, and admin unsubscribe."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from simple_module_db import finalize_session
from sm_records.contracts.newsletter import SubscriberHit
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_newsletter.campaigns.keila_audience import require_keila_client_config
from sm_newsletter.core import constants
from sm_newsletter.core.errors import NotFound
from sm_newsletter.core.errors_audience import NotSubscribed, UnknownSegment
from sm_newsletter.core.suppression import email_hash, suppress
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.types import KeilaContact
from sm_newsletter.models import Suppression

_TO_KEILA_STATUS: dict[str, str] = {
    "confirmed": "active",
    "unsubscribed": "unsubscribed",
    "bounced": "unreachable",
}
_FROM_KEILA_STATUS: dict[str, str] = {v: k for k, v in _TO_KEILA_STATUS.items()}


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def keila_contact_to_hit(contact: KeilaContact) -> SubscriberHit:
    """Map a Keila contact DTO to the newsletter :class:`SubscriberHit` shape."""
    return SubscriberHit(
        uuid=contact.id,
        email=contact.email,
        locale="",
        status=_FROM_KEILA_STATUS.get(contact.status, contact.status),
        confirmed_at=_parse_iso(contact.inserted_at),
        first_name=contact.first_name,
        last_name=contact.last_name,
        tags=[],
        trashed=False,
    )


def _merge_filter(base: dict[str, Any] | None, extra: dict[str, Any]) -> dict[str, Any]:
    if not base:
        return dict(extra)
    if any(k in base for k in extra):
        return {"$and": [base, extra]}
    return {**base, **extra}


async def keila_browse(
    session: AsyncSession,
    *,
    tenant_id: str,
    status: str | None,
    q: str | None,
    keila_segment_id: str | None,
    offset: int,
    limit: int,
    default_base_url: str = "",
) -> tuple[list[SubscriberHit], int, dict[str, int]]:
    """Query Keila contacts and status counts for the subscribers screen."""
    cfg = await require_keila_client_config(
        session, tenant_id=tenant_id, default_base_url=default_base_url
    )
    async with KeilaClient(cfg.effective_base_url, cfg.api_key) as client:
        base: dict[str, Any] | None = None
        if keila_segment_id:
            seg = await client.get_segment(keila_segment_id)
            if seg is None:
                raise UnknownSegment()
            base = dict(seg.filter) if seg.filter else None
        if q:
            base = _merge_filter(base, {"email": {"$like": f"%{q}%"}})
        counts: dict[str, int] = {}
        for ui_status, keila_status in _TO_KEILA_STATUS.items():
            flt = _merge_filter(base, {"status": keila_status})
            counts[ui_status] = (
                await client.list_contacts(filter_obj=flt, page=0, page_size=1)
            ).count
        if status is not None and status not in _TO_KEILA_STATUS:
            return [], 0, counts
        query_flt = _merge_filter(base, {"status": _TO_KEILA_STATUS[status]}) if status else base
        page_num = offset // limit if limit > 0 else 0
        page = await client.list_contacts(filter_obj=query_flt, page=page_num, page_size=limit)
    return [keila_contact_to_hit(c) for c in page.items], page.count, counts


async def keila_get_hit(
    session: AsyncSession,
    *,
    tenant_id: str,
    contact_id: str,
    default_base_url: str = "",
) -> SubscriberHit:
    """Fetch a single Keila contact by id, or raise :class:`NotFound`."""
    cfg = await require_keila_client_config(
        session, tenant_id=tenant_id, default_base_url=default_base_url
    )
    async with KeilaClient(cfg.effective_base_url, cfg.api_key) as client:
        contact = await client.get_contact(contact_id)
    if contact is None:
        raise NotFound()
    return keila_contact_to_hit(contact)


async def keila_unsubscribe(
    session: AsyncSession,
    *,
    tenant_id: str,
    contact_id: str,
    now: datetime,
    default_base_url: str = "",
) -> SubscriberHit:
    """Unsubscribe a Keila contact remotely and record a synced local suppression."""
    cfg = await require_keila_client_config(
        session, tenant_id=tenant_id, default_base_url=default_base_url
    )
    async with KeilaClient(cfg.effective_base_url, cfg.api_key) as client:
        existing = await client.get_contact(contact_id)
        if existing is None:
            raise NotFound()
        if existing.status == "unsubscribed":
            raise NotSubscribed()
        updated = await client.update_contact_status(contact_id, "unsubscribed")
    email = updated.email or existing.email
    await suppress(
        session,
        tenant_id=tenant_id,
        email=email,
        reason=constants.REASON_UNSUBSCRIBED,
        source=constants.SOURCE_ADMIN,
        list_type_key=constants.KEILA_LIST_KEY,
        now=now,
    )
    await session.execute(
        update(Suppression)
        .where(
            col(Suppression.tenant_id) == tenant_id,
            col(Suppression.email_hash) == email_hash(email),
            col(Suppression.reason) == constants.REASON_UNSUBSCRIBED,
            col(Suppression.list_type_key) == constants.KEILA_LIST_KEY,
        )
        .values(keila_contact_id=contact_id, keila_synced_at=now)
    )
    await finalize_session(session)
    return keila_contact_to_hit(updated)
