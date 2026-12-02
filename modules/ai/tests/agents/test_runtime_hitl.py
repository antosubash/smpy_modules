"""Tests for HITL pause, approve, deny, and forged-resume rejection in agent runtime."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic_ai import Agent, ApprovalRequired, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    AiRequestContext,
    ApprovalDecision,
    CustomEventEmitter,
)
from sm_ai.streaming.tanstack import EVENT_CUSTOM, TOOL_APPROVAL_EVENT_NAME


@dataclass
class _FakeThread:
    id: str
    status: str = "idle"
    pending_approval_json: dict[str, Any] | None = None
    history: list[ModelMessage] = field(default_factory=list)


class _FakeThreadStore:
    def __init__(self) -> None:
        self.threads: dict[str, _FakeThread] = {"th-1": _FakeThread(id="th-1")}

    async def get_thread(self, thread_id: str) -> _FakeThread | None:
        return self.threads.get(thread_id)

    async def claim_run(self, thread_id: str, *, expect_status: str = "idle") -> None:
        th = self.threads[thread_id]
        if th.status != expect_status:
            raise RuntimeError("thread busy")
        th.status = "running"

    async def finish_run(
        self, thread_id: str, *, input_tokens: int = 0, output_tokens: int = 0, requests: int = 0
    ) -> None:
        th = self.threads[thread_id]
        th.status = "idle"
        th.pending_approval_json = None

    async def pause_for_approval(
        self,
        thread_id: str,
        *,
        pending_approval: dict[str, Any],
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
    ) -> None:
        th = self.threads[thread_id]
        th.status = "awaiting_approval"
        th.pending_approval_json = pending_approval

    async def is_cancel_requested(self, _thread_id: str) -> bool:
        return False

    async def load_history(self, thread_id: str) -> list[ModelMessage]:
        return list(self.threads[thread_id].history)

    async def append_messages(
        self,
        thread_id: str,
        *,
        run_id: str,
        messages: Sequence[ModelMessage],
        input_tokens: int = 0,
        output_tokens: int = 0,
        model_name: str = "",
    ) -> None:
        self.threads[thread_id].history.extend(messages)


def _ctx() -> AiRequestContext:
    return AiRequestContext(tenant_id="t1", user_id="u1", roles=frozenset({"reviewer"}))


def _make_publish_agent(executed: list[str]) -> Agent[None, str]:
    step = 0

    def model_fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        if step == 1:
            return ModelResponse(
                parts=[ToolCallPart("publish", {"id": "p1"}, tool_call_id="tc-pub")]
            )
        return ModelResponse(parts=[TextPart("Done.")])

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal step
        step += 1
        if step == 1:
            yield {0: DeltaToolCall(name="publish", json_args='{"id":"p1"}', tool_call_id="tc-pub")}
        else:
            yield "Done."

    ag: Agent[None, str] = Agent(FunctionModel(model_fn, stream_function=stream_fn))

    @ag.tool
    async def publish(ctx: RunContext[None], id: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired(metadata={"action": "publish"})
        executed.append(id)
        return f"published:{id}"

    return ag


@pytest.mark.anyio
async def test_hitl_pause_forged_resume_rejected_and_approve_succeeds() -> None:
    executed: list[str] = []
    store = _FakeThreadStore()
    agent = _make_publish_agent(executed)

    paused = await run_agent(
        agent, "publish p1", context=_ctx(), store=store, thread_id="th-1", run_id="run-1"
    )
    assert paused.status == "awaiting_approval"
    assert paused.pending_approvals[0].tool_call_id == "tc-pub"
    assert store.threads["th-1"].status == "awaiting_approval"
    assert executed == []

    # Wrong run_id rejected.
    with pytest.raises(AgentRuntimeError) as exc_wrong_run:
        await run_agent(
            agent,
            context=_ctx(),
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="wrong-run", decisions={"tc-pub": True}),
        )
    assert exc_wrong_run.value.code == "approval_invalid"

    # Forged tool_call_id rejected.
    with pytest.raises(AgentRuntimeError) as exc_forged:
        await run_agent(
            agent,
            context=_ctx(),
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-1", decisions={"tc-forged": True}),
        )
    assert exc_forged.value.code == "approval_invalid"
    assert executed == []

    # Valid approve executes the tool and completes the run.
    resumed = await run_agent(
        agent,
        context=_ctx(),
        store=store,
        thread_id="th-1",
        resume=ApprovalDecision(run_id="run-1", decisions={"tc-pub": True}),
    )
    assert resumed.status == "completed"
    assert resumed.output == "Done."
    assert executed == ["p1"]
    assert store.threads["th-1"].status == "idle"

    # Resuming an idle thread is rejected.
    with pytest.raises(AgentRuntimeError) as exc_idle:
        await run_agent(
            agent,
            context=_ctx(),
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-1", decisions={"tc-pub": True}),
        )
    assert exc_idle.value.code == "approval_invalid"


@pytest.mark.anyio
async def test_hitl_stream_interrupt_and_deny_does_not_execute_tool() -> None:
    executed: list[str] = []
    store = _FakeThreadStore()
    agent = _make_publish_agent(executed)

    stream_chunks = [
        c
        async for c in stream_agent(
            agent, "publish p1", context=_ctx(), store=store, thread_id="th-1", run_id="run-2"
        )
    ]
    approval_chunks = [
        c
        for c in stream_chunks
        if c["type"] == EVENT_CUSTOM and c["name"] == TOOL_APPROVAL_EVENT_NAME
    ]
    assert len(approval_chunks) == 1
    assert approval_chunks[0]["value"]["toolCallId"] == "tc-pub"
    assert stream_chunks[-1]["finishReason"] == "tool_approval"

    denied = await run_agent(
        agent,
        context=_ctx(),
        store=store,
        thread_id="th-1",
        resume=ApprovalDecision(
            run_id="run-2",
            decisions={"tc-pub": False},
            denial_reasons={"tc-pub": "Not ready"},
        ),
    )
    assert denied.status == "completed"
    assert executed == []


@pytest.mark.anyio
async def test_custom_events_stream_immediately_while_tool_is_blocked() -> None:
    gate = asyncio.Event()
    emitter = CustomEventEmitter()
    step = 0

    async def stream_fn(
        _m: list[ModelMessage], _i: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal step
        step += 1
        if step == 1:
            yield {0: DeltaToolCall(name="slow_tool", json_args="{}", tool_call_id="tc-slow")}
        else:
            yield "Done."

    ag: Agent[AiRequestContext, str] = Agent(FunctionModel(stream_function=stream_fn))

    @ag.tool
    async def slow_tool(ctx: RunContext[AiRequestContext]) -> str:
        assert ctx.deps.custom_events is not None
        await ctx.deps.custom_events.emit("progress", {"step": "working"})
        await gate.wait()
        return "finished"

    ctx = _ctx()
    gen = stream_agent(
        AgentDefinition(id="s", title="S", agent=ag, deps_factory=lambda c: c),
        "run",
        context=ctx,
        custom_events=emitter,
    )
    saw_custom_before_unblock = False
    async for chunk in gen:
        if chunk["type"] == EVENT_CUSTOM and chunk["name"] == "progress":
            assert not gate.is_set()
            saw_custom_before_unblock = True
            gate.set()
    assert saw_custom_before_unblock
