"""Tests for PageBuilder's optional ``simple_module_chat`` provider."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from pagebuilder.content.chat_provider import PROVIDER_ID, register_chat_provider_if_installed
from pagebuilder.content.service.pages import PagesService
from pagebuilder.contracts.schemas import PageCreate
from pagebuilder.core.permissions import PERM_EDIT
from pagebuilder.core.tenancy import tenant_scope
from pagebuilder.models import MediaAsset, Page, PageStatus
from pg_support import make_db_state
from pydantic_ai import ApprovalRequired, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from sm_ai.contracts import AiRequestContext
from sm_chat.agent.toolset import CompositeChatToolset
from sm_chat.contracts import ChatContext, get_chat_provider
from sqlalchemy.ext.asyncio import AsyncSession


def _run_ctx(
    session: AsyncSession,
    *,
    tenant_id: str = "default",
    permissions: frozenset[str] = frozenset({PERM_EDIT}),
    approved: bool = False,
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
        tool_call_approved=approved,
    )


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    register_chat_provider_if_installed(app)

    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None
    assert provider.id == "pagebuilder"
    assert provider.title == "PageBuilder"
    assert len(provider.suggested_prompts) >= 2


async def test_permission_gating_hides_tools_without_edit(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    denied_tools = await composite.get_tools(_run_ctx(db, permissions=frozenset()))
    assert denied_tools == {}

    allowed_tools = await composite.get_tools(_run_ctx(db, permissions=frozenset({PERM_EDIT})))
    assert set(allowed_tools) == {
        "pagebuilder__list_pages",
        "pagebuilder__get_page",
        "pagebuilder__search_pages",
        "pagebuilder__list_media",
        "pagebuilder__create_draft_page",
    }


async def test_read_tools_and_context_resolver(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    svc = PagesService(db)
    page = await svc.create(
        PageCreate(
            title="About Us",
            slug="about-us",
            locale="en",
            meta_title="About Our Org",
            meta_description="Org mission statement",
            draft_data={
                "root": {"props": {"title": "About Us"}},
                "content": [{"type": "Text", "props": {"text": "Hello from our mission page."}}],
                "zones": {},
            },
        )
    )
    db.add(
        MediaAsset(
            filename="hero.jpg",
            original_filename="hero.jpg",
            content_type="image/jpeg",
            alt_text="",
        )
    )
    db.add(
        MediaAsset(
            filename="team.jpg",
            original_filename="team.jpg",
            content_type="image/jpeg",
            alt_text="Team photo",
        )
    )
    await db.flush()

    ctx = _run_ctx(db)
    tools = await composite.get_tools(ctx)

    listed = await composite.call_tool(
        "pagebuilder__list_pages", {}, ctx, tools["pagebuilder__list_pages"]
    )
    assert len(listed) == 1
    assert listed[0]["slug"] == "about-us"
    assert listed[0]["admin_url"] == f"/pagebuilder/{page.id}/edit"

    detail = await composite.call_tool(
        "pagebuilder__get_page", {"page_id": str(page.id)}, ctx, tools["pagebuilder__get_page"]
    )
    assert detail["meta_title"] == "About Our Org"
    assert "Hello from our mission page." in detail["prose_summary"]
    assert detail["admin_url"] == f"/pagebuilder/{page.id}/edit"

    found = await composite.call_tool(
        "pagebuilder__search_pages", {"query": "About"}, ctx, tools["pagebuilder__search_pages"]
    )
    assert [p["slug"] for p in found] == ["about-us"]

    missing_alt = await composite.call_tool(
        "pagebuilder__list_media",
        {"missing_alt_only": True},
        ctx,
        tools["pagebuilder__list_media"],
    )
    assert [m["filename"] for m in missing_alt] == ["hero.jpg"]

    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None and provider.context_resolver is not None
    blurb = await provider.context_resolver(ctx.deps, f"/pagebuilder/{page.id}/edit")
    assert blurb is not None
    assert "About Us" in blurb


async def test_create_draft_page_requires_approval_then_creates_draft(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    unapproved = _run_ctx(db, approved=False)
    tools = await composite.get_tools(unapproved)
    with pytest.raises(ApprovalRequired) as exc_info:
        await composite.call_tool(
            "pagebuilder__create_draft_page",
            {"title": "Launch Plan", "intro_text": "Initial outline."},
            unapproved,
            tools["pagebuilder__create_draft_page"],
        )
    assert exc_info.value.metadata == {"module": "pagebuilder", "action": "create_draft_page"}

    approved = _run_ctx(db, approved=True)
    created = await composite.call_tool(
        "pagebuilder__create_draft_page",
        {"title": "Launch Plan", "intro_text": "Initial outline."},
        approved,
        tools["pagebuilder__create_draft_page"],
    )
    assert created["status"] == PageStatus.DRAFT.value
    assert created["slug"] == "launch-plan"
    assert created["admin_url"].startswith("/pagebuilder/")

    stored = await db.get(Page, int(created["id"]))
    assert stored is not None
    assert stored.status == PageStatus.DRAFT


@pytest.mark.unbound_tenant
async def test_tenant_isolation_blocks_cross_tenant_reads() -> None:
    state = await make_db_state()
    try:
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)

        async with state.session_factory() as session_a:
            with tenant_scope("tenant-a"):
                page_a = await PagesService(session_a).create(
                    PageCreate(title="Tenant A Secret", slug="tenant-a-secret", locale="en")
                )
                session_a.add(
                    MediaAsset(
                        filename="secret-a.png",
                        original_filename="secret-a.png",
                        content_type="image/png",
                        alt_text="",
                    )
                )
                await session_a.commit()
                page_a_id = page_a.id

        async with state.session_factory() as session_b:
            ctx_b = _run_ctx(session_b, tenant_id="tenant-b")
            tools = await composite.get_tools(ctx_b)
            pages_b = await composite.call_tool(
                "pagebuilder__list_pages", {}, ctx_b, tools["pagebuilder__list_pages"]
            )
            media_b = await composite.call_tool(
                "pagebuilder__list_media", {}, ctx_b, tools["pagebuilder__list_media"]
            )
            got_b = await composite.call_tool(
                "pagebuilder__get_page",
                {"page_id": str(page_a_id)},
                ctx_b,
                tools["pagebuilder__get_page"],
            )
            assert pages_b == []
            assert media_b == []
            assert got_b == {"error": "Page not found"}
    finally:
        await state.engine.dispose()
