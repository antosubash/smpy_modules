"""Regression tests ensuring post-execution failures never replay approved tools."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from pydantic_ai import Agent, ApprovalRequired, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import AgentRuntimeError, AiRequestContext, ApprovalDecision
from sm_ai.streaming.tanstack import EVENT_RUN_ERROR

from .test_runtime_resume_unwind import _NoneClaimStore


def _make_post_tool_failure_agent(executed: list[str]) -> Agent[None, str]:
    """First call requests approval; second call fails AFTER the approved tool runs."""
    step = 0

    def model_fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        if step == 1:
            return ModelResponse(
                parts=[ToolCallPart("publish", {"id": "p1"}, tool_call_id="tc-pub")]
            )
        raise RuntimeError("provider failed after tool")

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal step
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(name="publish", json_args='{"id":"p1"}', tool_call_id="tc-pub")
            }
            return
        raise RuntimeError("provider failed after tool")

    ag: Agent[None, str] = Agent(FunctionModel(model_fn, stream_function=stream_fn))

    @ag.tool
    async def publish(ctx: RunContext[None], id: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired(metadata={"action": "publish"})
        executed.append(id)
        return f"published:{id}"

    return ag


@pytest.mark.anyio
async def test_post_execution_failure_consumes_approval_in_run_agent() -> None:
    executed: list[str] = []
    store = _NoneClaimStore()
    agent = _make_post_tool_failure_agent(executed)
    ctx = AiRequestContext(tenant_id="t1", user_id="u1")

    paused = await run_agent(
        agent, "publish p1", context=ctx, store=store, thread_id="th-1", run_id="run-a"
    )
    assert paused.status == "awaiting_approval"

    with pytest.raises(AgentRuntimeError):
        await run_agent(
            agent,
            context=ctx,
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-a", decisions={"tc-pub": True}),
        )

    assert executed == ["p1"]
    assert store.threads["th-1"].status == "idle"
    assert store.threads["th-1"].pending_approval_json is None

    with pytest.raises(AgentRuntimeError) as exc_info:
        await run_agent(
            agent,
            context=ctx,
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-a", decisions={"tc-pub": True}),
        )
    assert exc_info.value.code == "approval_invalid"
    assert executed == ["p1"]


@pytest.mark.anyio
async def test_post_execution_failure_consumes_approval_in_stream_agent() -> None:
    executed: list[str] = []
    store = _NoneClaimStore()
    agent = _make_post_tool_failure_agent(executed)
    ctx = AiRequestContext(tenant_id="t1", user_id="u1")

    paused = await run_agent(
        agent, "publish p1", context=ctx, store=store, thread_id="th-1", run_id="run-b"
    )
    assert paused.status == "awaiting_approval"

    events = [
        ev
        async for ev in stream_agent(
            agent,
            context=ctx,
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-b", decisions={"tc-pub": True}),
        )
    ]
    assert any(ev["type"] == EVENT_RUN_ERROR for ev in events)
    assert executed == ["p1"]
    assert store.threads["th-1"].status == "idle"
    assert store.threads["th-1"].pending_approval_json is None

    with pytest.raises(AgentRuntimeError) as exc_info:
        await run_agent(
            agent,
            context=ctx,
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-b", decisions={"tc-pub": True}),
        )
    assert exc_info.value.code == "approval_invalid"
    assert executed == ["p1"]
