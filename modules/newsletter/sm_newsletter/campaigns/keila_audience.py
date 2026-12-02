"""Keila audience resolution and recipient counting.

When a campaign targets the tenant's Keila list (``KEILA_LIST_KEY``), its
audience is either ``"all"`` (all active Keila contacts) or
``"keila_segment:<id>"`` (a Keila segment whose JSON filter is frozen into
``CampaignRender.audience_filters`` as a single JSON string).
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.core.errors import KeilaNotConfigured, SenderNotConfigured
from sm_newsletter.core.errors_audience import InvalidAudience, UnknownSegment
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import ResolvedKeilaConfig, resolve_keila_config
from sm_newsletter.keila.types import PlaintextKeilaKey


async def resolve_keila_for_send(
    session: AsyncSession, *, tenant_id: str, default_base_url: str
) -> ResolvedKeilaConfig:
    """Resolve the tenant's Keila config for sending, refusing plaintext API keys."""
    try:
        return await resolve_keila_config(
            session, tenant_id, default_base_url, refuse_plaintext=True
        )
    except PlaintextKeilaKey as exc:
        raise SenderNotConfigured(str(exc)) from None


async def require_keila_client_config(
    session: AsyncSession, *, tenant_id: str, default_base_url: str
) -> ResolvedKeilaConfig:
    """Return the tenant's Keila config for API reads, or raise :class:`KeilaNotConfigured`."""
    cfg = await resolve_keila_config(session, tenant_id, default_base_url)
    if not (cfg.enabled and cfg.effective_base_url and cfg.api_key):
        raise KeilaNotConfigured()
    return cfg


def merge_active_filter(seg_filter: dict[str, Any] | None) -> dict[str, Any]:
    """Combine a Keila segment filter with ``{"status": "active"}``."""
    if not seg_filter:
        return {"status": "active"}
    if "status" in seg_filter:
        return {"$and": [{"status": "active"}, seg_filter]}
    return {**seg_filter, "status": "active"}


async def keila_audience_filters(
    session: AsyncSession,
    *,
    tenant_id: str,
    kind: str,
    keila_segment_id: str | None,
    default_base_url: str = "",
) -> list[str]:
    """Resolve a Keila audience to its frozen filter list (``[]`` or ``[json]``)."""
    if kind == "all":
        return []
    if kind != "keila_segment" or not keila_segment_id:
        raise InvalidAudience()
    cfg = await require_keila_client_config(
        session, tenant_id=tenant_id, default_base_url=default_base_url
    )
    async with KeilaClient(cfg.effective_base_url, cfg.api_key) as client:
        seg = await client.get_segment(keila_segment_id)
    if seg is None:
        raise UnknownSegment()
    return [json.dumps(seg.filter or {}, separators=(",", ":"))]


async def keila_audience_count(
    session: AsyncSession,
    *,
    tenant_id: str,
    kind: str,
    keila_segment_id: str | None,
    default_base_url: str = "",
) -> int:
    """Count active Keila contacts matching ``kind`` / ``keila_segment_id``."""
    if kind not in ("all", "keila_segment"):
        raise InvalidAudience()
    cfg = await require_keila_client_config(
        session, tenant_id=tenant_id, default_base_url=default_base_url
    )
    async with KeilaClient(cfg.effective_base_url, cfg.api_key) as client:
        if kind == "all":
            page = await client.list_contacts(filter_obj={"status": "active"}, page=0, page_size=1)
            return page.count
        assert keila_segment_id is not None
        seg = await client.get_segment(keila_segment_id)
        if seg is None:
            raise UnknownSegment()
        merged = merge_active_filter(seg.filter)
        page = await client.list_contacts(filter_obj=merged, page=0, page_size=1)
        return page.count
