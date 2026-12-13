"""End-to-end tests for ``chat.assistant`` through ``sm_ai.contracts.run_agent``."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from pydantic_ai import RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import AiRequestContext, ApprovalDecision, ToolPolicy, run_agent
from sm_chat.agent.definition import (
    build_chat_agent_definition,
    sanitize_current_path,
    sanitize_locale,
)
from sm_chat.contracts import ChatContext, ChatProvider, register_chat_provider


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/pagebuilder/pages/42", "/pagebuilder/pages/42"),
        ("  /news/articles  ", "/news/articles"),
        ("//evil.example/x", None),
        ("https://evil.example/x", None),
        ("relative/path", None),
        ("/bad\nnewline", None),
        ("/" + "a" * 300, None),
        ("", None),
        (123, None),
    ],
)
def test_sanitize_current_path(raw: object, expected: str | None) -> None:
    assert sanitize_current_path(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("de", "de"),
        ("de-AT", "de"),
        ("en-US", "en"),
        ("fr", "en"),
        (None, "en"),
    ],
)
def test_sanitize_locale(raw: object, expected: str) -> None:
    assert sanitize_locale(raw) == expected


async def test_single_system_message_and_permission_scoped_instructions() -> None:
    app = FastAPI()
    news_ts: FunctionToolset[ChatContext] = FunctionToolset()
    secret_ts: FunctionToolset[ChatContext] = FunctionToolset()

    @news_ts.tool
    async def list_articles(ctx: RunContext[ChatContext]) -> str:
        return "2 articles"

    @secret_ts.tool
    async def secret_tool(ctx: RunContext[ChatContext]) -> str:
        return "classified"

    async def news_instructions(ctx: ChatContext) -> str:
        return f"Use list_articles for tenant {ctx.ai_context.tenant_id}."

    async def resolve_news_path(ctx: ChatContext, path: str) -> str | None:
        if path.startswith("/news/"):
            return f"User is inspecting news route {path}."
        return None

    async def failing_resolver(_ctx: ChatContext, _path: str) -> str | None:
        raise RuntimeError("boom")

    register_chat_provider(
        app,
        ChatProvider(
            id="news",
            title="News",
            instructions=news_instructions,
            toolset=news_ts,
            policies={"list_articles": ToolPolicy(permissions=("news.view",))},
            context_resolver=resolve_news_path,
        ),
    )
    register_chat_provider(
        app,
        ChatProvider(
            id="secret",
            title="Secret",
            instructions="SECRET_GUIDANCE_MUST_NOT_LEAK",
            toolset=secret_ts,
            policies={"secret_tool": ToolPolicy(permissions=("secret.admin",))},
            context_resolver=failing_resolver,
        ),
    )

    seen_instructions: list[str | None] = []
    seen_system_parts: list[int] = []

    def model_fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen_instructions.append(info.instructions)
        for msg in messages:
            if isinstance(msg, ModelRequest):
                seen_system_parts.append(
                    sum(1 for part in msg.parts if isinstance(part, SystemPromptPart))
                )
        return ModelResponse(parts=[TextPart("All clear.")])

    defn = build_chat_agent_definition(app)
    ai_ctx = AiRequestContext(
        tenant_id="acme",
        user_id="user-1",
        permissions=frozenset({"chat.use", "news.view"}),
        request_metadata={"current_path": "/news/articles/7", "locale": "de"},
    )
    result = await run_agent(defn, "Hello", context=ai_ctx, model=FunctionModel(model_fn))

    assert result.status == "completed"
    assert result.output == "All clear."
    assert len(seen_instructions) == 1
    instructions = seen_instructions[0] or ""
    assert "News" in instructions
    assert "tenant acme" in instructions
    assert "User is inspecting news route /news/articles/7." in instructions
    assert "German" in instructions
    assert "SECRET_GUIDANCE_MUST_NOT_LEAK" not in instructions
    # vLLM/Qwen3 compatibility: no separate SystemPromptPart messages alongside instructions.
    assert all(count == 0 for count in seen_system_parts)


async def test_hitl_pause_and_resume_through_sm_ai_runtime() -> None:
    app = FastAPI()
    created: list[str] = []
    pb_ts: FunctionToolset[ChatContext] = FunctionToolset()

    @pb_ts.tool
    async def create_draft_page(ctx: RunContext[ChatContext], title: str) -> str:
        created.append(title)
        return f"Created draft '{title}' at /pagebuilder/pages/99"

    register_chat_provider(
        app,
        ChatProvider(
            id="pagebuilder",
            title="PageBuilder",
            instructions="Use create_draft_page to draft new pages.",
            toolset=pb_ts,
            policies={
                "create_draft_page": ToolPolicy(
                    permissions=("pagebuilder.edit",),
                    requires_approval=True,
                )
            },
        ),
    )

    def model_fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if any(
            isinstance(m, ModelRequest)
            and any(getattr(p, "part_kind", "") == "tool-return" for p in m.parts)
            for m in messages
        ):
            return ModelResponse(parts=[TextPart("Draft page created.")])
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name="pagebuilder__create_draft_page",
                    args={"title": "Welcome"},
                    tool_call_id="call-1",
                )
            ]
        )

    defn = build_chat_agent_definition(app)
    ai_ctx = AiRequestContext(
        tenant_id="default",
        user_id="user-1",
        permissions=frozenset({"chat.use", "pagebuilder.edit"}),
    )
    model = FunctionModel(model_fn)

    paused = await run_agent(defn, "Draft a Welcome page", context=ai_ctx, model=model)
    assert paused.status == "awaiting_approval"
    assert created == []
    assert len(paused.pending_approvals) == 1
    approval = paused.pending_approvals[0]
    assert approval.tool_name == "pagebuilder__create_draft_page"

    resumed = await run_agent(
        defn,
        context=ai_ctx,
        model=model,
        message_history=paused.all_messages,
        pending_approvals={
            "run_id": paused.run_id,
            "approvals": [
                {
                    "tool_call_id": approval.tool_call_id,
                    "tool_name": approval.tool_name,
                    "args": approval.args,
                }
            ],
        },
        resume=ApprovalDecision(
            run_id=paused.run_id,
            decisions={approval.tool_call_id: True},
        ),
    )
    assert resumed.status == "completed"
    assert resumed.output == "Draft page created."
    assert created == ["Welcome"]


async def test_chat_agent_builds_relative_thread_url_for_long_job_notification(monkeypatch):
    app = FastAPI()
    defn = build_chat_agent_definition(app)
    assert defn.thread_url is not None
    assert defn.thread_url("th/1 2") == "/chat/?thread=th%2F1%202"

    sent: list[dict[str, object]] = []

    async def _fake_notify_in_worker(**kwargs: object) -> list[str]:
        sent.append(kwargs)
        return ["n-1"]

    monkeypatch.delenv("SM_I18N_DEFAULT_LOCALE", raising=False)
    monkeypatch.delenv("SM_MODULES_ENABLED", raising=False)
    monkeypatch.setattr("sm_ai.core._notification_format._worker_modules_enabled", lambda: None)
    monkeypatch.setattr("sm_ai.core._notification_format._worker_default_locale", lambda: None)
    monkeypatch.setattr("sm_ai.core.services._current", None)
    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _fake_notify_in_worker)

    def model_fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart("All done.")])

    ai_ctx = AiRequestContext(
        tenant_id="org-chat",
        user_id="user-chat",
        permissions=frozenset({"chat.use"}),
    )
    res = await run_agent(
        defn,
        "Run a long summary",
        context=ai_ctx,
        thread_id="thread-42",
        model=FunctionModel(model_fn),
        run_id="chat-run-1",
        notify_after_seconds=0.0,
    )
    assert res.status == "completed"
    assert len(sent) == 1
    assert sent[0]["tenant_id"] == "org-chat"
    assert sent[0]["recipients"] == ["user-chat"]
    assert sent[0]["kind"] == "ai.job_finished"
    assert sent[0]["link"] == "/chat/?thread=thread-42"
    assert sent[0]["dedupe_key"] == "ai.job_finished:completed:chat-run-1"
