"""Tests for ``CompositeChatToolset`` namespacing, fail-closed gating, and HITL."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from pydantic_ai import ApprovalRequired, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage
from sm_ai.contracts import AiRequestContext, ToolPermissionError, ToolPolicy
from sm_chat.agent.toolset import CompositeChatToolset, provider_has_permitted_tools
from sm_chat.contracts import ChatContext, ChatProvider, register_chat_provider


def _run_ctx(
    app: FastAPI,
    *,
    permissions: frozenset[str] = frozenset(),
    roles: frozenset[str] = frozenset(),
    approved: bool = False,
) -> RunContext[ChatContext]:
    ai_ctx = AiRequestContext(
        tenant_id="default",
        user_id="user-1",
        roles=roles,
        permissions=permissions,
    )
    chat_ctx = ChatContext(ai_context=ai_ctx)
    return RunContext(
        deps=chat_ctx,
        model=TestModel(),
        usage=RunUsage(),
        tool_call_approved=approved,
    )


def _build_toolset(label: str) -> FunctionToolset[ChatContext]:
    ts: FunctionToolset[ChatContext] = FunctionToolset()

    @ts.tool
    async def list_items(ctx: RunContext[ChatContext]) -> str:
        return f"{label}:items"

    @ts.tool
    async def unlisted_secret(ctx: RunContext[ChatContext]) -> str:
        return f"{label}:secret"

    @ts.tool
    async def create_draft(ctx: RunContext[ChatContext], title: str) -> str:
        return f"{label}:draft:{title}"

    return ts


async def test_prefixing_and_multi_provider_collision_safety() -> None:
    app = FastAPI()
    register_chat_provider(
        app,
        ChatProvider(
            id="alpha",
            title="Alpha",
            instructions="",
            toolset=_build_toolset("alpha"),
            policies={"list_items": ToolPolicy(permissions=("alpha.view",))},
        ),
    )
    register_chat_provider(
        app,
        ChatProvider(
            id="beta",
            title="Beta",
            instructions="",
            toolset=lambda _ctx: _build_toolset("beta"),
            policies={"list_items": ToolPolicy(permissions=("beta.view",))},
        ),
    )

    composite = CompositeChatToolset(app=app)
    ctx = _run_ctx(app, permissions=frozenset({"alpha.view", "beta.view"}))
    tools = await composite.get_tools(ctx)

    assert set(tools) == {"alpha__list_items", "beta__list_items"}
    assert await composite.call_tool("alpha__list_items", {}, ctx, tools["alpha__list_items"]) == (
        "alpha:items"
    )
    assert await composite.call_tool("beta__list_items", {}, ctx, tools["beta__list_items"]) == (
        "beta:items"
    )


async def test_fail_closed_default_policy_blocks_unlisted_even_for_wildcard() -> None:
    app = FastAPI()
    provider = ChatProvider(
        id="alpha",
        title="Alpha",
        instructions="",
        toolset=_build_toolset("alpha"),
        policies={"list_items": ToolPolicy(permissions=("alpha.view",))},
    )
    register_chat_provider(app, provider)
    composite = CompositeChatToolset(app=app)

    superuser_ctx = _run_ctx(app, permissions=frozenset({"*"}), roles=frozenset({"admin"}))
    tools = await composite.get_tools(superuser_ctx)
    assert "alpha__list_items" in tools
    assert "alpha__unlisted_secret" not in tools

    with pytest.raises(ToolPermissionError):
        await composite.call_tool(
            "alpha__unlisted_secret",
            {},
            superuser_ctx,
            tools["alpha__list_items"],
        )


async def test_permission_filtering_hides_and_rejects_unauthorized_tools() -> None:
    app = FastAPI()
    provider = ChatProvider(
        id="news",
        title="News",
        instructions="",
        toolset=_build_toolset("news"),
        policies={"list_items": ToolPolicy(permissions=("news.view",))},
    )
    register_chat_provider(app, provider)
    composite = CompositeChatToolset(app=app)

    viewer_ctx = _run_ctx(app, permissions=frozenset({"chat.use"}))
    assert not provider_has_permitted_tools(provider, viewer_ctx.deps.ai_context)
    assert await composite.get_tools(viewer_ctx) == {}

    allowed_ctx = _run_ctx(app, permissions=frozenset({"chat.use", "news.view"}))
    assert provider_has_permitted_tools(provider, allowed_ctx.deps.ai_context)
    allowed_tools = await composite.get_tools(allowed_ctx)
    assert set(allowed_tools) == {"news__list_items"}

    with pytest.raises(ToolPermissionError):
        await composite.call_tool(
            "news__list_items",
            {},
            viewer_ctx,
            allowed_tools["news__list_items"],
        )


async def test_hitl_approval_required_then_succeeds_after_approval() -> None:
    app = FastAPI()
    register_chat_provider(
        app,
        ChatProvider(
            id="pagebuilder",
            title="PageBuilder",
            instructions="",
            toolset=_build_toolset("pb"),
            policies={
                "create_draft": ToolPolicy(
                    permissions=("pagebuilder.edit",),
                    requires_approval=True,
                    approval_metadata={"action": "create_draft_page"},
                )
            },
        ),
    )
    composite = CompositeChatToolset(app=app)
    unapproved_ctx = _run_ctx(app, permissions=frozenset({"pagebuilder.edit"}), approved=False)
    tools = await composite.get_tools(unapproved_ctx)
    tool = tools["pagebuilder__create_draft"]

    with pytest.raises(ApprovalRequired) as exc_info:
        await composite.call_tool(
            "pagebuilder__create_draft", {"title": "About"}, unapproved_ctx, tool
        )
    assert exc_info.value.metadata == {"action": "create_draft_page"}

    approved_ctx = _run_ctx(app, permissions=frozenset({"pagebuilder.edit"}), approved=True)
    result = await composite.call_tool(
        "pagebuilder__create_draft",
        {"title": "About"},
        approved_ctx,
        tool,
    )
    assert result == "pb:draft:About"
