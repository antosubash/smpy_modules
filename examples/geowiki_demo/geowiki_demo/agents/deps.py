"""Agent dependencies, scope authorization, and attachment resolution.

Demonstrates three core ``simple_module_ai`` extension hooks:
1. ``deps_factory`` — validates ``request_metadata`` and binds ``AiRequestContext``
   (including ``custom_events``) into domain dependencies.
2. ``authorize_scope`` — enforces campaign-level authorization before thread
   creation or message streaming.
3. ``attachment_resolver`` — resolves ``{"type": "ref", "ref": "parcel:<id>/sentinel2"}``
   references into authorized server-side ``BinaryContent`` PNG bytes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from pydantic_ai import BinaryContent
from sm_ai.contracts import AiRequestContext

from geowiki_demo import constants
from geowiki_demo.domain.store import CAMPAIGNS, GeoWikiStore, get_store, render_sentinel2_png

_PARCEL_REF_RE = re.compile(r"^parcel:(?P<parcel_id>[A-Za-z0-9_-]+)/sentinel2$")


@dataclass(slots=True)
class GeoWikiDeps:
    """Per-request dependency object injected into every GeoWiki agent tool."""

    ai_context: AiRequestContext
    store: GeoWikiStore
    campaign_id: str
    active_parcel_id: str | None = None
    viewport: dict[str, Any] | None = None

    async def emit(self, name: str, value: dict[str, Any]) -> None:
        """Emit a custom AG-UI SSE event if streaming is active."""
        emitter = self.ai_context.custom_events
        if emitter is not None:
            await emitter.emit(name, value)


def make_deps_factory(app: FastAPI):
    """Return an async ``deps_factory(ctx) -> GeoWikiDeps`` bound to ``app``."""

    async def build_deps(ctx: AiRequestContext) -> GeoWikiDeps:
        meta = ctx.request_metadata or {}
        raw_parcel = meta.get("active_parcel_id")
        active_parcel_id = (
            str(raw_parcel).strip() if isinstance(raw_parcel, str) and raw_parcel else None
        )
        raw_viewport = meta.get("viewport")
        viewport = raw_viewport if isinstance(raw_viewport, dict) else None
        campaign_id = ctx.scope_id or constants.DEFAULT_CAMPAIGN_ID
        return GeoWikiDeps(
            ai_context=ctx,
            store=get_store(app),
            campaign_id=campaign_id,
            active_parcel_id=active_parcel_id,
            viewport=viewport,
        )

    return build_deps


async def authorize_campaign_scope(
    ctx: AiRequestContext,
    scope_type: str | None,
    scope_id: str | None,
) -> bool:
    """Allow unscoped threads or threads bound to a known GeoWiki campaign."""
    if scope_type is None and scope_id is None:
        return True
    if scope_type != constants.SCOPE_TYPE_CAMPAIGN:
        return False
    return bool(scope_id and scope_id in CAMPAIGNS)


def make_attachment_resolver(app: FastAPI):
    """Return an async ``attachment_resolver(ctx, ref) -> BinaryContent`` bound to ``app``."""

    async def resolve_parcel_attachment(ctx: AiRequestContext, ref: str) -> BinaryContent:
        match = _PARCEL_REF_RE.match(ref.strip())
        if match is None:
            raise ValueError(
                f"Unsupported attachment ref {ref!r}; expected 'parcel:<id>/sentinel2'."
            )
        parcel_id = match.group("parcel_id")
        parcel = get_store(app).get(parcel_id)
        if parcel is None:
            raise ValueError(f"Unknown parcel {parcel_id!r} in attachment ref.")
        if ctx.scope_id and parcel.campaign_id != ctx.scope_id:
            raise PermissionError(
                f"Parcel {parcel_id!r} does not belong to campaign {ctx.scope_id!r}."
            )
        return BinaryContent(data=render_sentinel2_png(parcel), media_type="image/png")

    return resolve_parcel_attachment
