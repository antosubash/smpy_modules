"""Tests for Newsletter's optional ``simple_module_chat`` provider."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from pydantic_ai import ApprovalRequired, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from sm_ai.contracts import AiRequestContext
from sm_chat.agent.toolset import CompositeChatToolset
from sm_chat.contracts import ChatContext, get_chat_provider
from sm_newsletter.content.chat_provider import PROVIDER_ID, register_chat_provider_if_installed
from sm_newsletter.core import constants
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign, Send
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import make_db_state
from tests.support.records_seed import seed_list


def _run_ctx(
    session: AsyncSession,
    *,
    tenant_id: str = "default",
    permissions: frozenset[str] = frozenset({constants.PERM_VIEW}),
    approved: bool = False,
) -> RunContext[ChatContext]:
    ai_ctx = AiRequestContext(
        tenant_id=tenant_id,
        user_id="user-1",
        roles=frozenset({"admin"}),
        permissions=permissions,
        session=session,
    )
    return RunContext(
        deps=ChatContext(ai_context=ai_ctx),
        model=TestModel(),
        usage=RunUsage(),
        tool_call_approved=approved,
    )


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    register_chat_provider_if_installed(app)

    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None
    assert provider.id == "newsletter"
    assert provider.title == "Newsletter"
    assert len(provider.suggested_prompts) >= 1


async def test_permission_gating_view_vs_edit() -> None:
    state = await make_db_state()
    try:
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)

        async with state.session_factory() as db:
            assert await composite.get_tools(_run_ctx(db, permissions=frozenset())) == {}

            view_tools = await composite.get_tools(
                _run_ctx(db, permissions=frozenset({constants.PERM_VIEW}))
            )
            assert set(view_tools) == {
                "newsletter__list_campaigns",
                "newsletter__get_campaign",
                "newsletter__list_templates",
            }

            edit_tools = await composite.get_tools(
                _run_ctx(db, permissions=frozenset({constants.PERM_VIEW, constants.PERM_EDIT}))
            )
            assert "newsletter__create_draft_campaign" in edit_tools
    finally:
        await state.engine.dispose()


async def test_read_tools_metrics_and_no_subscriber_pii() -> None:
    state = await make_db_state()
    try:
        await seed_list(state, "default")
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)

        async with state.session_factory() as db:
            campaign = Campaign(
                tenant_id="default",
                name="Spring Update",
                list_type_key="news",
                subject="Hello Spring",
                preheader="Fresh news inside",
                status="sent",
                body=[
                    {"type": "Heading", "props": {"id": "h1", "text": "Welcome", "level": "1"}},
                    {
                        "type": "RichText",
                        "props": {"id": "r1", "html": "<p>Quarterly highlights</p>"},
                    },
                ],
                recipient_count=120,
                sent_count=118,
                open_unique_count=64,
                click_unique_count=19,
            )
            db.add(campaign)
            await db.flush()
            db.add(
                Send(
                    tenant_id="default",
                    campaign_id=campaign.id,
                    record_uuid="sub-uuid-1",
                    email="private-subscriber@secret.example",
                    first_name="Alice Secret",
                    status="sent",
                )
            )
            await db.commit()

            ctx = _run_ctx(db)
            tools = await composite.get_tools(ctx)

            listed = await composite.call_tool(
                "newsletter__list_campaigns", {}, ctx, tools["newsletter__list_campaigns"]
            )
            assert len(listed) == 1
            assert listed[0]["name"] == "Spring Update"
            assert listed[0]["admin_url"] == f"/admin/newsletter/campaigns/{campaign.id}"

            detail = await composite.call_tool(
                "newsletter__get_campaign",
                {"campaign_id": str(campaign.id)},
                ctx,
                tools["newsletter__get_campaign"],
            )
            assert detail["subject"] == "Hello Spring"
            assert "Welcome" in detail["body_summary"]
            assert "Quarterly highlights" in detail["body_summary"]
            assert detail["metrics"]["sent_count"] == 118
            assert detail["metrics"]["open_unique_count"] == 64
            assert detail["metrics"]["click_unique_count"] == 19

            # Strict privacy: zero subscriber emails, names, or recipient rows.
            serialized = str(listed) + str(detail)
            assert "private-subscriber@secret.example" not in serialized
            assert "Alice Secret" not in serialized
            assert "subscribers" not in detail
            assert "recipients" not in detail

            templates = await composite.call_tool(
                "newsletter__list_templates", {}, ctx, tools["newsletter__list_templates"]
            )
            assert len(templates) >= 1
            assert {"id", "name", "updated_at"} <= set(templates[0])
    finally:
        await state.engine.dispose()


async def test_create_draft_campaign_requires_hitl_approval_then_creates_draft() -> None:
    state = await make_db_state()
    try:
        await seed_list(state, "default")
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)
        perms = frozenset({constants.PERM_VIEW, constants.PERM_EDIT})

        async with state.session_factory() as db:
            unapproved = _run_ctx(db, permissions=perms, approved=False)
            tools = await composite.get_tools(unapproved)
            args = {
                "name": "Autumn Digest",
                "subject": "Autumn Highlights",
                "preheader": "What is new this month",
                "body_text": "First paragraph.\n\nSecond paragraph.",
            }
            with pytest.raises(ApprovalRequired) as exc_info:
                await composite.call_tool(
                    "newsletter__create_draft_campaign",
                    args,
                    unapproved,
                    tools["newsletter__create_draft_campaign"],
                )
            assert exc_info.value.metadata == {
                "module": "newsletter",
                "action": "create_draft_campaign",
            }

            approved = _run_ctx(db, permissions=perms, approved=True)
            created = await composite.call_tool(
                "newsletter__create_draft_campaign",
                args,
                approved,
                tools["newsletter__create_draft_campaign"],
            )
            assert created["name"] == "Autumn Digest"
            assert created["status"] == "draft"
            assert created["admin_url"].startswith("/admin/newsletter/campaigns/")
    finally:
        await state.engine.dispose()


@pytest.mark.unbound_tenant
async def test_tenant_isolation_blocks_cross_tenant_reads() -> None:
    state = await make_db_state()
    try:
        await seed_list(state, "tenant-a")
        await seed_list(state, "tenant-b")
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)

        async with state.session_factory() as session_a:
            with tenant_scope("tenant-a"):
                camp_a = Campaign(
                    tenant_id="tenant-a",
                    name="Tenant A Secret",
                    list_type_key="news",
                    subject="Private",
                )
                session_a.add(camp_a)
                await session_a.commit()
                camp_a_id = camp_a.id

        async with state.session_factory() as session_b:
            ctx_b = _run_ctx(session_b, tenant_id="tenant-b")
            tools = await composite.get_tools(ctx_b)
            assert (
                await composite.call_tool(
                    "newsletter__list_campaigns", {}, ctx_b, tools["newsletter__list_campaigns"]
                )
                == []
            )
            assert await composite.call_tool(
                "newsletter__get_campaign",
                {"campaign_id": str(camp_a_id)},
                ctx_b,
                tools["newsletter__get_campaign"],
            ) == {"error": "Campaign not found"}

            provider = get_chat_provider(app, PROVIDER_ID)
            assert provider is not None and provider.context_resolver is not None
            path = f"{constants.VIEW_PREFIX}/campaigns/{camp_a_id}"
            assert await provider.context_resolver(ctx_b.deps, path) is None

            ctx_a = _run_ctx(session_b, tenant_id="tenant-a")
            resolved = await provider.context_resolver(ctx_a.deps, f"{path}/report")
            assert resolved is not None
            assert "Tenant A Secret" in resolved and f"campaign_id={camp_a_id}" in resolved
            assert await provider.context_resolver(ctx_a.deps, f"{constants.VIEW_PREFIX}/") is None
            unauth = _run_ctx(session_b, tenant_id="tenant-a", permissions=frozenset()).deps
            assert await provider.context_resolver(unauth, path) is None
    finally:
        await state.engine.dispose()
