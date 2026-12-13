"""Unit tests for AI long-job notifications: registration, completion, failure, links, dedupe."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic_ai import Agent, DeferredToolRequests, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    ApprovalDecision,
    PendingApprovalItem,
)
from sm_ai.core import constants
from sm_ai.core import notifications as ai_notifications
from sm_ai.core._notification_format import (
    EXPECTED_CATALOGUE_KEYS,
)
from sm_ai.module import AiModule
from sm_notifications.contracts import get_kind
from sm_notifications.module import NotificationsModule

from ._notification_helpers import all_notifications, failing_model, make_ctx, make_defn, text_model

_LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_ai" / "locales"


def test_import_time_kind_registration_and_catalogue_parity():
    """Kinds are already registered at import time and locale keys match code exactly."""
    assert NotificationsModule().meta.name in AiModule().meta.optional_depends_on

    # Verify import-time registration BEFORE calling register_notification_kinds().
    en = json.loads((_LOCALES_DIR / "en.json").read_text(encoding="utf-8"))
    de = json.loads((_LOCALES_DIR / "de.json").read_text(encoding="utf-8"))
    assert set(en["notifications"]) == EXPECTED_CATALOGUE_KEYS
    assert set(de["notifications"]) == EXPECTED_CATALOGUE_KEYS

    for key, expected_label_key in (
        (
            constants.NOTIFICATION_KIND_JOB_FINISHED,
            constants.NOTIFICATION_KIND_JOB_FINISHED_LABEL_KEY,
        ),
        (
            constants.NOTIFICATION_KIND_JOB_FAILED,
            constants.NOTIFICATION_KIND_JOB_FAILED_LABEL_KEY,
        ),
    ):
        kind = get_kind(key)
        assert kind.label_key == expected_label_key
        assert kind.label
        rel_leaf = expected_label_key.removeprefix(f"{constants.LOCALE_NAMESPACE}.notifications.")
        assert en["notifications"][rel_leaf]
        assert de["notifications"][rel_leaf]

    # Repeated registration is idempotent.
    assert ai_notifications.register_notification_kinds() is True


async def test_run_agent_notifies_on_long_completion_with_relative_link(notif_db):
    defn = make_defn(thread_url=lambda tid: f"/chat/?thread={tid}")
    result = await run_agent(
        defn,
        "summarise this",
        context=make_ctx(user_id="user-42"),
        thread_id="th-9",
        model=text_model("summary"),
        run_id="run-finish-1",
        notify_after_seconds=0.0,
    )
    assert result.status == "completed"
    rows = await all_notifications(notif_db, "default")
    assert len(rows) == 1
    assert rows[0].user_id == "user-42"
    assert rows[0].kind == constants.NOTIFICATION_KIND_JOB_FINISHED
    assert rows[0].title == "Demo Agent finished"
    assert rows[0].link == "/chat/?thread=th-9"
    assert rows[0].dedupe_key == "ai.job_finished:completed:run-finish-1"


async def test_stream_agent_notifies_on_long_completion_and_failure(notif_db):
    defn = make_defn(title="Workspace Assistant", thread_url=lambda tid: f"/chat/?thread={tid}")
    chunks = [
        c
        async for c in stream_agent(
            defn,
            "hello",
            context=make_ctx(user_id="user-7"),
            thread_id="th-stream",
            model=text_model("ok"),
            run_id="run-stream-ok",
            notify_after_seconds=0.0,
        )
    ]
    assert any(c.get("type") == "RUN_FINISHED" for c in chunks)

    err_chunks = [
        c
        async for c in stream_agent(
            defn,
            "boom",
            context=make_ctx(user_id="user-7"),
            thread_id="th-stream",
            model=failing_model(RuntimeError("upstream timeout")),
            run_id="run-stream-fail",
            notify_after_seconds=0.0,
        )
    ]
    assert any(c.get("type") == "RUN_ERROR" for c in err_chunks)

    rows = await all_notifications(notif_db, "default")
    by_kind = {r.kind: r for r in rows}
    assert set(by_kind) == {
        constants.NOTIFICATION_KIND_JOB_FINISHED,
        constants.NOTIFICATION_KIND_JOB_FAILED,
    }
    assert by_kind[constants.NOTIFICATION_KIND_JOB_FINISHED].link == "/chat/?thread=th-stream"
    assert by_kind[constants.NOTIFICATION_KIND_JOB_FAILED].title == "Workspace Assistant failed"
    assert (
        by_kind[constants.NOTIFICATION_KIND_JOB_FAILED].body
        == "Your AI job could not be completed."
    )
    assert by_kind[constants.NOTIFICATION_KIND_JOB_FAILED].link == "/chat/?thread=th-stream"


async def test_short_run_disabled_and_exact_30s_threshold(notif_db, monkeypatch):
    url_calls = 0

    def _counting_url(tid: str) -> str:
        nonlocal url_calls
        url_calls += 1
        return f"/chat/?thread={tid}"

    defn = make_defn(thread_url=_counting_url)
    await run_agent(
        defn, "quick", context=make_ctx(), thread_id="t-1", model=text_model(), run_id="run-short"
    )
    await run_agent(
        defn,
        "disabled",
        context=make_ctx(),
        thread_id="t-1",
        model=text_model(),
        run_id="run-disabled",
        notify_after_seconds=-1.0,
    )
    assert await all_notifications(notif_db, "default") == []
    assert url_calls == 0

    await run_agent(
        defn,
        "qualifying",
        context=make_ctx(),
        thread_id="t-1",
        model=text_model(),
        run_id="run-ok-url",
        notify_after_seconds=0.0,
    )
    assert url_calls == 1

    # Exact 30.0s default boundary qualifies.
    monkeypatch.setattr(ai_notifications.time, "monotonic", lambda: 130.0)
    assert ai_notifications._should_notify(100.0, None) is True
    assert ai_notifications._should_notify(100.001, None) is False


async def test_cancelled_error_does_not_notify(notif_db):
    defn = make_defn()
    with pytest.raises(AgentRuntimeError, match="Cancelled"):
        await run_agent(
            defn,
            "cancel",
            context=make_ctx(),
            model=failing_model(AgentRuntimeError("cancelled", "Cancelled by user")),
            run_id="run-cancel-1",
            notify_after_seconds=0.0,
        )
    assert await all_notifications(notif_db, "default") == []


async def test_approval_pause_and_resume_with_same_run_id_both_notify(notif_db):
    agent: Agent[None, str | DeferredToolRequests] = Agent(
        deps_type=None, output_type=[str, DeferredToolRequests]
    )

    @agent.tool(requires_approval=True)
    async def publish(_ctx: RunContext[None], title: str) -> str:
        return f"published:{title}"

    def _model(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        if len(messages) == 1:
            return ModelResponse(
                parts=[ToolCallPart("publish", {"title": "News"}, tool_call_id="tc-1")]
            )
        return ModelResponse(parts=[TextPart("Published.")])

    defn = AgentDefinition(
        id="hitl.agent",
        title="Workspace Assistant",
        agent=agent,
        deps_factory=lambda _ctx: None,
    )
    ctx = make_ctx(user_id="user-hitl")
    paused = await run_agent(
        defn,
        "publish",
        context=ctx,
        model=FunctionModel(_model),
        run_id="shared-hitl-run",
        notify_after_seconds=0.0,
    )
    assert paused.status == "awaiting_approval"
    assert paused.pending_approvals == (
        PendingApprovalItem(
            interrupt_id="shared-hitl-run:tc-1",
            tool_call_id="tc-1",
            tool_name="publish",
            args={"title": "News"},
        ),
    )

    # Duplicate delivery of the exact same approval pause is deduplicated.
    await run_agent(
        defn,
        "publish",
        context=ctx,
        model=FunctionModel(_model),
        run_id="shared-hitl-run",
        notify_after_seconds=0.0,
    )

    # Resuming with the SAME explicit run_id still emits the completion notification.
    item = paused.pending_approvals[0]
    resumed = await run_agent(
        defn,
        None,
        context=ctx,
        model=FunctionModel(_model),
        run_id="shared-hitl-run",
        pending_approvals={
            "run_id": paused.run_id,
            "approvals": [
                {
                    "tool_call_id": item.tool_call_id,
                    "tool_name": item.tool_name,
                    "args": item.args,
                }
            ],
        },
        resume=ApprovalDecision(run_id="shared-hitl-run", decisions={"tc-1": True}),
        message_history=paused.all_messages,
        notify_after_seconds=0.0,
    )
    assert resumed.status == "completed"
    rows = await all_notifications(notif_db, "default")
    assert len(rows) == 2
    assert {r.title for r in rows} == {
        "Workspace Assistant is waiting for approval",
        "Workspace Assistant finished",
    }
    assert len({r.dedupe_key for r in rows}) == 2
