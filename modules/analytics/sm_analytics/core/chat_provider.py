"""Optional ``simple_module_chat`` provider for Analytics.

Registers read-only tools (gated by ``analytics.view``) for listing analytics
properties and reading strictly-aggregate traffic summaries with period-over-period
deltas. Never exposes visitor identifiers, session IDs, IP addresses, user-agents,
or individual event rows.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_analytics.core import constants
from sm_analytics.models import AnalyticsProperty
from sm_analytics.reporting.reports import report_aggregates
from sm_analytics.reporting.summary import build_summary_payload, previous_period

if TYPE_CHECKING:
    from pydantic_ai import RunContext
    from sm_chat.contracts import ChatContext, ChatProvider
else:
    try:
        from pydantic_ai import RunContext
        from sm_chat.contracts import ChatContext, ChatProvider
    except ImportError:  # pragma: no cover - optional [chat] extra absent
        RunContext = Any
        ChatContext = Any
        ChatProvider = Any

PROVIDER_ID = "analytics"
PROVIDER_TITLE = "Analytics"
_MAX_LIMIT = 50
_MAX_DAYS = 365
_TOP_ITEMS = 10
_PROPERTY_PATH_RE = re.compile(
    rf"^{re.escape(constants.VIEW_PREFIX)}/properties/([^/]+)(?:/report)?/?$"
)

_INSTRUCTIONS = (
    "You can inspect Analytics properties and aggregate traffic summaries (visits, "
    "pageviews, top pages, referrers, devices, and period-over-period changes). "
    "All Analytics tools are read-only and return aggregate metrics only. "
    "Always include the clickable admin_url when referring to a property."
)


def _require_session(ctx: RunContext[ChatContext]) -> AsyncSession:
    session = ctx.deps.ai_context.session
    if session is None:
        raise RuntimeError("Analytics chat tools require an active database session.")
    return session


def _require_tenant(ctx: RunContext[ChatContext]) -> str:
    tenant_id = ctx.deps.ai_context.tenant_id
    if not tenant_id:
        raise RuntimeError("Analytics chat tools require a bound tenant_id.")
    return tenant_id


def _clamp_limit(limit: int, default: int) -> int:
    return default if limit <= 0 else min(limit, _MAX_LIMIT)


def _clamp_days(days: int) -> int:
    return 30 if days <= 0 else min(days, _MAX_DAYS)


def _property_admin_url(property_id: str) -> str:
    return f"{constants.VIEW_PREFIX}/?property={property_id}"


def _primary_domain(prop: AnalyticsProperty) -> str:
    if isinstance(prop.origins, list) and prop.origins:
        return str(prop.origins[0])
    return ""


def _serialize_property(prop: AnalyticsProperty) -> dict[str, Any]:
    return {
        "id": prop.id,
        "name": prop.name,
        "domain": _primary_domain(prop),
        "kind": prop.kind,
        "enabled": prop.enabled,
        "admin_url": _property_admin_url(prop.id),
    }


def _top_breakdown(
    breakdowns: dict[str, list[dict[str, Any]]], key: str, label_field: str
) -> list[dict[str, Any]]:
    rows = breakdowns.get(key, [])
    return [
        {
            label_field: str(row.get("label") or row.get("value") or "Unknown"),
            "count": int(row["count"]),
        }
        for row in rows[:_TOP_ITEMS]
    ]


def _extract_property_id(current_path: str) -> str | None:
    parts = urlsplit(current_path)
    if (match := _PROPERTY_PATH_RE.match(parts.path)) is not None:
        return match.group(1).strip() or None
    if parts.path.rstrip("/") == constants.VIEW_PREFIX:
        vals = parse_qs(parts.query).get("property")
        return vals[0].strip() if vals and vals[0].strip() else None
    return None


async def _resolve_property_context(chat_ctx: ChatContext, current_path: str) -> str | None:
    from sm_ai.contracts import ToolPolicy

    if not (prop_id := _extract_property_id(current_path)):
        return None
    ai_ctx = chat_ctx.ai_context
    if ai_ctx.session is None or not ai_ctx.tenant_id:
        return None
    if not ToolPolicy(permissions=(constants.PERM_VIEW,)).is_allowed(ai_ctx):
        return None
    stmt = select(AnalyticsProperty).where(
        col(AnalyticsProperty.tenant_id) == ai_ctx.tenant_id, col(AnalyticsProperty.id) == prop_id
    )
    if (prop := (await ai_ctx.session.execute(stmt)).scalars().first()) is None:
        return None
    return (
        f"The user is currently viewing Analytics property {prop.name!r} "
        f"(property_id={prop.id}, domain={_primary_domain(prop)!r})."
    )


def build_chat_provider() -> ChatProvider:
    """Build the Analytics ``ChatProvider`` descriptor."""
    from pydantic_ai.toolsets import FunctionToolset
    from sm_ai.contracts import ToolPolicy
    from sm_chat.contracts import ChatSuggestedPrompt

    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def list_properties(
        ctx: RunContext[ChatContext],
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List Analytics properties belonging to the current tenant."""
        db = _require_session(ctx)
        tenant_id = _require_tenant(ctx)
        stmt = (
            select(AnalyticsProperty)
            .where(col(AnalyticsProperty.tenant_id) == tenant_id)
            .order_by(col(AnalyticsProperty.name))
            .limit(_clamp_limit(limit, 20))
        )
        rows = list((await db.execute(stmt)).scalars().all())
        return [_serialize_property(prop) for prop in rows]

    @toolset.tool
    async def get_report_summary(
        ctx: RunContext[ChatContext],
        property_id: str | None = None,
        days: int = 30,
    ) -> dict[str, Any]:
        """Return aggregate traffic metrics and period-over-period delta for a property."""
        db = _require_session(ctx)
        tenant_id = _require_tenant(ctx)
        clamped_days = _clamp_days(days)

        if property_id is not None and property_id.strip():
            stmt = select(AnalyticsProperty).where(
                col(AnalyticsProperty.tenant_id) == tenant_id,
                col(AnalyticsProperty.id) == property_id.strip(),
            )
            found = (await db.execute(stmt)).scalars().first()
            if found is None:
                return {"error": "Property not found"}
            prop = found
        else:
            stmt = (
                select(AnalyticsProperty)
                .where(col(AnalyticsProperty.tenant_id) == tenant_id)
                .order_by(col(AnalyticsProperty.name))
                .limit(_MAX_LIMIT)
            )
            props = list((await db.execute(stmt)).scalars().all())
            if not props:
                return {"error": "No analytics properties configured."}
            if len(props) > 1:
                return {
                    "error": "Multiple analytics properties found; please specify property_id.",
                    "properties": [_serialize_property(item) for item in props],
                }
            prop = props[0]

        end = datetime.now(UTC).date()
        start = end - timedelta(days=clamped_days - 1)
        current = await report_aggregates(db, tenant_id, prop, start=start, end=end)
        prev_range = previous_period(start, end)
        previous = (
            await report_aggregates(db, tenant_id, prop, start=prev_range[0], end=prev_range[1])
            if prev_range is not None
            else None
        )
        summary = build_summary_payload(
            prop_name=prop.name,
            prop_kind=prop.kind,
            start=start,
            end=end,
            current=current,
            prev_range=prev_range,
            previous=previous,
            filters={},
        )
        totals = current["totals"]
        breakdowns = current["breakdowns"]
        return {
            "property": _serialize_property(prop),
            "period": {"start": start.isoformat(), "end": end.isoformat(), "days": clamped_days},
            "previous_period": (
                {
                    "start": prev_range[0].isoformat(),
                    "end": prev_range[1].isoformat(),
                    "days": clamped_days,
                }
                if prev_range is not None
                else None
            ),
            "totals": {
                "visits": int(totals.get("sessions", 0)),
                "visitors": int(totals.get("visitors", 0)),
                "sessions": int(totals.get("sessions", 0)),
                "pageviews": int(totals.get("pageviews", 0)),
                "events": int(totals.get("events", 0)),
            },
            "changes": summary["changes"],
            "top_pages": _top_breakdown(breakdowns, "path", "path"),
            "top_referrers": _top_breakdown(breakdowns, "referrer", "referrer"),
            "devices": _top_breakdown(breakdowns, "device", "device"),
            "admin_url": _property_admin_url(prop.id),
        }

    read_policy = ToolPolicy(permissions=(constants.PERM_VIEW,))
    return ChatProvider(
        id=PROVIDER_ID,
        title=PROVIDER_TITLE,
        instructions=_INSTRUCTIONS,
        toolset=toolset,
        policies={
            "list_properties": read_policy,
            "get_report_summary": read_policy,
        },
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="analytics.traffic_trend",
                label="How is site traffic trending over the last 30 days?",
                prompt="How is site traffic trending over the last 30 days?",
                required_permissions=(constants.PERM_VIEW,),
            ),
        ),
        context_resolver=_resolve_property_context,
    )


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the Analytics chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(), replace=True)
