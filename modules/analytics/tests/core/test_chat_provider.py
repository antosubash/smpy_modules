"""Tests for Analytics's optional ``simple_module_chat`` provider."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from sm_ai.contracts import AiRequestContext
from sm_analytics.core import constants
from sm_analytics.core.chat_provider import PROVIDER_ID, register_chat_provider_if_installed
from sm_analytics.models import AnalyticsEvent, AnalyticsProperty, AnalyticsSession
from sm_chat.agent.toolset import CompositeChatToolset
from sm_chat.contracts import ChatContext, get_chat_provider
from sqlalchemy.ext.asyncio import AsyncSession


def _run_ctx(
    session: AsyncSession,
    *,
    tenant_id: str = "default",
    permissions: frozenset[str] = frozenset({constants.PERM_VIEW}),
) -> RunContext[ChatContext]:
    ai_ctx = AiRequestContext(
        tenant_id=tenant_id,
        user_id="user-1",
        roles=frozenset(),
        permissions=permissions,
        session=session,
    )
    return RunContext(
        deps=ChatContext(ai_context=ai_ctx),
        model=TestModel(),
        usage=RunUsage(),
        tool_call_approved=False,
    )


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    register_chat_provider_if_installed(app)

    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None
    assert provider.id == "analytics"
    assert provider.title == "Analytics"
    assert len(provider.suggested_prompts) >= 1


async def test_permission_gating_and_read_only_surface(factory) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    async with factory() as db:
        assert await composite.get_tools(_run_ctx(db, permissions=frozenset())) == {}
        tools = await composite.get_tools(
            _run_ctx(db, permissions=frozenset({constants.PERM_VIEW}))
        )
        assert set(tools) == {
            "analytics__list_properties",
            "analytics__get_report_summary",
        }


async def test_report_summary_aggregates_delta_and_no_visitor_pii(factory) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    now = datetime.now(UTC)
    prev_ts = now - timedelta(days=35)

    async with factory() as db:
        prop = AnalyticsProperty(
            tenant_id="default",
            name="Main Site",
            kind="public",
            origins=["https://example.org"],
            enabled=True,
        )
        db.add(prop)
        await db.flush()

        sess_cur = AnalyticsSession(
            tenant_id="default",
            property_id=prop.id,
            visitor="secret-visitor-hash-12345",
            started_at=now,
            last_seen=now,
        )
        sess_prev = AnalyticsSession(
            tenant_id="default",
            property_id=prop.id,
            visitor="secret-visitor-hash-99999",
            started_at=prev_ts,
            last_seen=prev_ts,
        )
        db.add_all([sess_cur, sess_prev])
        await db.flush()

        db.add_all(
            [
                AnalyticsEvent(
                    tenant_id="default",
                    property_id=prop.id,
                    session_id=sess_cur.id,
                    event_id="evt-1",
                    visitor=sess_cur.visitor,
                    created_at=now,
                    kind="pageview",
                    path="/pricing",
                    referrer="https://search.example",
                    device="desktop",
                ),
                AnalyticsEvent(
                    tenant_id="default",
                    property_id=prop.id,
                    session_id=sess_cur.id,
                    event_id="evt-2",
                    visitor=sess_cur.visitor,
                    created_at=now,
                    kind="pageview",
                    path="/docs",
                    referrer="",
                    device="mobile",
                ),
                AnalyticsEvent(
                    tenant_id="default",
                    property_id=prop.id,
                    session_id=sess_prev.id,
                    event_id="evt-3",
                    visitor=sess_prev.visitor,
                    created_at=prev_ts,
                    kind="pageview",
                    path="/pricing",
                    referrer="",
                    device="desktop",
                ),
            ]
        )
        await db.commit()

        ctx = _run_ctx(db)
        tools = await composite.get_tools(ctx)

        props = await composite.call_tool(
            "analytics__list_properties", {}, ctx, tools["analytics__list_properties"]
        )
        assert len(props) == 1
        assert props[0]["name"] == "Main Site"
        assert props[0]["domain"] == "https://example.org"
        assert props[0]["admin_url"] == f"/analytics/?property={prop.id}"

        # Omitting property_id auto-selects when the tenant has a single property.
        summary = await composite.call_tool(
            "analytics__get_report_summary",
            {"days": 30},
            ctx,
            tools["analytics__get_report_summary"],
        )
        assert summary["totals"]["pageviews"] == 2
        assert summary["totals"]["visits"] == 1
        assert summary["totals"]["visitors"] == 1
        assert summary["changes"]["pageviews"]["previous"] == 1
        assert summary["changes"]["pageviews"]["delta"] == 1
        assert {row["path"] for row in summary["top_pages"]} == {"/pricing", "/docs"}
        assert {row["device"] for row in summary["devices"]} == {"desktop", "mobile"}
        assert summary["admin_url"] == f"/analytics/?property={prop.id}"

        # Strict privacy: never expose raw visitor hashes, session IDs, or event IDs.
        serialized = str(summary)
        assert "secret-visitor-hash" not in serialized
        assert sess_cur.id not in serialized
        assert "evt-1" not in serialized
        assert "user_agent" not in serialized


async def test_multi_property_disambiguation_and_tenant_isolation(factory) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    async with factory() as db:
        prop_a1 = AnalyticsProperty(tenant_id="tenant-a", name="Site A1", origins=["https://a1.test"])
        prop_a2 = AnalyticsProperty(tenant_id="tenant-a", name="Site A2", origins=["https://a2.test"])
        db.add_all([prop_a1, prop_a2])
        await db.commit()

        ctx_a = _run_ctx(db, tenant_id="tenant-a")
        tools_a = await composite.get_tools(ctx_a)
        ambiguous = await composite.call_tool(
            "analytics__get_report_summary", {}, ctx_a, tools_a["analytics__get_report_summary"]
        )
        assert "error" in ambiguous
        assert len(ambiguous["properties"]) == 2

        ctx_b = _run_ctx(db, tenant_id="tenant-b")
        tools_b = await composite.get_tools(ctx_b)
        assert (
            await composite.call_tool(
                "analytics__list_properties", {}, ctx_b, tools_b["analytics__list_properties"]
            )
            == []
        )
        cross = await composite.call_tool(
            "analytics__get_report_summary",
            {"property_id": prop_a1.id},
            ctx_b,
            tools_b["analytics__get_report_summary"],
        )
        assert cross == {"error": "Property not found"}
        provider = get_chat_provider(app, PROVIDER_ID)
        assert provider is not None and provider.context_resolver is not None

        resolved_qs = await provider.context_resolver(
            ctx_a.deps, f"{constants.VIEW_PREFIX}/?property={prop_a1.id}"
        )
        assert resolved_qs is not None
        assert "Site A1" in resolved_qs and f"property_id={prop_a1.id}" in resolved_qs
        assert "https://a1.test" in resolved_qs

        resolved_path = await provider.context_resolver(
            ctx_a.deps, f"{constants.VIEW_PREFIX}/properties/{prop_a2.id}/report"
        )
        assert resolved_path is not None and "Site A2" in resolved_path

        assert await provider.context_resolver(ctx_a.deps, "/analytics/") is None
        assert (
            await provider.context_resolver(
                ctx_b.deps, f"{constants.VIEW_PREFIX}/?property={prop_a1.id}"
            )
            is None
        )
        unauth = _run_ctx(db, tenant_id="tenant-a", permissions=frozenset()).deps
        assert (
            await provider.context_resolver(
                unauth, f"{constants.VIEW_PREFIX}/?property={prop_a1.id}"
            )
            is None
        )
