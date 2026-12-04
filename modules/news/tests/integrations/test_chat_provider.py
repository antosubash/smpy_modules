"""Tests for News's optional ``simple_module_chat`` provider."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from news.content.articles import ArticlesService
from news.core import constants
from news.core.tenancy import tenant_scope
from news.integrations.chat_provider import PROVIDER_ID, register_chat_provider_if_installed
from news.models import ArticleStatus, NewsArticle, NewsCategory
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
    permissions: frozenset[str] = frozenset({constants.PERM_VIEW, constants.PERM_EDIT}),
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
    assert provider.id == "news"
    assert provider.title == "News"
    assert len(provider.suggested_prompts) >= 2


async def test_permission_gating_separates_view_and_edit(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    none_tools = await composite.get_tools(_run_ctx(db, permissions=frozenset()))
    assert none_tools == {}

    view_tools = await composite.get_tools(
        _run_ctx(db, permissions=frozenset({constants.PERM_VIEW}))
    )
    assert set(view_tools) == {
        "news__list_articles",
        "news__get_article",
        "news__list_categories",
    }

    full_tools = await composite.get_tools(
        _run_ctx(db, permissions=frozenset({constants.PERM_VIEW, constants.PERM_EDIT}))
    )
    assert "news__create_draft_article" in full_tools


async def test_read_tools_return_articles_and_categories(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    db.add(NewsCategory(name="Research", slug="research", position=1))
    article = await ArticlesService(db).create(
        title="Climate Update",
        locale="en",
        category="Research",
        draft_data={
            "root": {"props": {"title": "Climate Update"}},
            "content": [{"type": "Text", "props": {"text": "Key research findings for 2026."}}],
            "zones": {},
        },
    )
    article.meta_description = "Short climate summary."
    db.add(article)
    await db.flush()

    # Viewer-only principal cannot see unpublished drafts
    viewer_ctx = _run_ctx(db, permissions=frozenset({constants.PERM_VIEW}))
    viewer_tools = await composite.get_tools(viewer_ctx)
    assert (
        await composite.call_tool(
            "news__list_articles", {}, viewer_ctx, viewer_tools["news__list_articles"]
        )
        == []
    )
    hidden = await composite.call_tool(
        "news__get_article",
        {"article_id": str(article.id)},
        viewer_ctx,
        viewer_tools["news__get_article"],
    )
    assert hidden == {"error": "Article not found"}

    # Editor principal can read drafts and categories
    ctx = _run_ctx(db, permissions=frozenset({constants.PERM_VIEW, constants.PERM_EDIT}))
    tools = await composite.get_tools(ctx)

    listed = await composite.call_tool("news__list_articles", {}, ctx, tools["news__list_articles"])
    assert len(listed) == 1
    assert listed[0]["title"] == "Climate Update"
    assert listed[0]["excerpt"] == "Short climate summary."
    assert listed[0]["admin_url"] == f"/admin/news/articles/{article.id}/edit"

    detail = await composite.call_tool(
        "news__get_article", {"article_id": str(article.id)}, ctx, tools["news__get_article"]
    )
    assert detail["category"] == "Research"
    assert "Key research findings for 2026." in detail["body_summary"]
    assert detail["admin_url"] == f"/admin/news/articles/{article.id}/edit"

    cats = await composite.call_tool(
        "news__list_categories", {}, ctx, tools["news__list_categories"]
    )
    assert any(c["slug"] == "research" and c["name"] == "Research" for c in cats)


async def test_create_draft_article_requires_approval_then_creates_draft(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    db.add(NewsCategory(name="Announcements", slug="announcements", position=1))
    await db.flush()

    unapproved = _run_ctx(db, approved=False)
    tools = await composite.get_tools(unapproved)
    with pytest.raises(ApprovalRequired) as exc_info:
        await composite.call_tool(
            "news__create_draft_article",
            {
                "title": "Spring Release",
                "excerpt": "Highlights from spring.",
                "body_text": "Full release details.",
                "category_slug": "announcements",
            },
            unapproved,
            tools["news__create_draft_article"],
        )
    assert exc_info.value.metadata == {"module": "news", "action": "create_draft_article"}

    approved = _run_ctx(db, approved=True)
    created = await composite.call_tool(
        "news__create_draft_article",
        {
            "title": "Spring Release",
            "excerpt": "Highlights from spring.",
            "body_text": "Full release details.",
            "category_slug": "announcements",
        },
        approved,
        tools["news__create_draft_article"],
    )
    assert created["status"] == ArticleStatus.DRAFT.value
    assert created["admin_url"].startswith("/admin/news/articles/")

    stored = await db.get(NewsArticle, int(created["id"]))
    assert stored is not None
    assert stored.status == ArticleStatus.DRAFT
    assert stored.category == "Announcements"
    assert stored.meta_description == "Highlights from spring."


@pytest.mark.unbound_tenant
async def test_tenant_isolation_blocks_cross_tenant_reads() -> None:
    state = await make_db_state()
    try:
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)

        async with state.session_factory() as session_a:
            with tenant_scope("tenant-a"):
                article_a = await ArticlesService(session_a).create(
                    title="Tenant A Private Story",
                    locale="en",
                    category="Internal",
                )
                await session_a.commit()
                article_a_id = article_a.id

        async with state.session_factory() as session_b:
            ctx_b = _run_ctx(session_b, tenant_id="tenant-b")
            tools = await composite.get_tools(ctx_b)
            listed_b = await composite.call_tool(
                "news__list_articles", {}, ctx_b, tools["news__list_articles"]
            )
            got_b = await composite.call_tool(
                "news__get_article",
                {"article_id": str(article_a_id)},
                ctx_b,
                tools["news__get_article"],
            )
            assert listed_b == []
            assert got_b == {"error": "Article not found"}
            provider = get_chat_provider(app, PROVIDER_ID)
            assert provider is not None and provider.context_resolver is not None
            path = f"{constants.VIEW_PREFIX}/articles/{article_a_id}/edit"
            assert await provider.context_resolver(ctx_b.deps, path) is None
    finally:
        await state.engine.dispose()


async def test_context_resolver_gates_drafts_and_permissions(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None and provider.context_resolver is not None

    draft = await ArticlesService(db).create(title="Draft Story", locale="en", category="News")
    published = await ArticlesService(db).create(title="Live Story", locale="en", category="News")
    published.status = ArticleStatus.PUBLISHED
    db.add(published)
    await db.flush()

    draft_path = f"{constants.VIEW_PREFIX}/articles/{draft.id}/edit"
    pub_path = f"{constants.VIEW_PREFIX}/articles/{published.id}/preview?tab=seo"

    editor = _run_ctx(db, permissions=frozenset({constants.PERM_VIEW, constants.PERM_EDIT})).deps
    viewer = _run_ctx(db, permissions=frozenset({constants.PERM_VIEW})).deps
    unauth = _run_ctx(db, permissions=frozenset()).deps

    resolved = await provider.context_resolver(editor, draft_path)
    assert resolved is not None
    assert "Draft Story" in resolved and f"article_id={draft.id}" in resolved
    assert await provider.context_resolver(viewer, draft_path) is None
    pub_resolved = await provider.context_resolver(viewer, pub_path)
    assert pub_resolved is not None and "Live Story" in pub_resolved
    assert await provider.context_resolver(unauth, pub_path) is None
    assert await provider.context_resolver(editor, "/admin/news/") is None
