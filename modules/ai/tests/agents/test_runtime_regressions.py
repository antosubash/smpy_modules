"""Regression tests for runtime claiming, unwind, usage carry-over, validators, and streaming."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic_ai import Agent, ApprovalRequired, DeferredToolRequests, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    AiRequestContext,
    ApprovalDecision,
)
from sm_ai.streaming.tanstack import EVENT_RUN_STARTED


@dataclass
class _FakeThread:
    id: str
    status: str = "idle"
    pending_approval_json: dict[str, Any] | None = None
    history: list[ModelMessage] = field(default_factory=list)
    persisted_models: list[str] = field(default_factory=list)


class _AtomicFakeStore:
    def __init__(self) -> None:
        self.threads: dict[str, _FakeThread] = {"th-1": _FakeThread(id="th-1")}
        self.cancel_polls: int = 0

    async def get_thread(self, thread_id: str) -> _FakeThread | None:
        return self.threads.get(thread_id)

    async def claim_run(
        self,
        thread_id: str,
        *,
        expect_status: str = "idle",
        expected_pending_run_id: str | None = None,
    ) -> _FakeThread:
        th = self.threads[thread_id]
        if th.status != expect_status:
            raise RuntimeError("thread busy")
        if expected_pending_run_id is not None:
            actual = (th.pending_approval_json or {}).get("run_id")
            if actual != expected_pending_run_id:
                raise RuntimeError("stale pending run_id")
        th.status = "running"
        return th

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
        self.cancel_polls += 1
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
        th = self.threads[thread_id]
        th.history.extend(messages)
        th.persisted_models.append(model_name)


def _ctx() -> AiRequestContext:
    return AiRequestContext(tenant_id="t1", user_id="u1")


@pytest.mark.anyio
async def test_stale_approval_resume_cannot_claim_newer_paused_run() -> None:
    executed: list[str] = []
    store = _AtomicFakeStore()
    store.threads["th-1"].status = "awaiting_approval"
    store.threads["th-1"].pending_approval_json = {
        "run_id": "run-B",
        "turn_requests": 0,
        "turn_tokens": 0,
        "approvals": [
            {"tool_call_id": "tc-1", "tool_name": "publish", "args": {"id": "B"}, "metadata": {}}
        ],
    }

    ag: Agent[None, str] = Agent(TestModel())

    @ag.tool
    async def publish(ctx: RunContext[None], id: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        executed.append(id)
        return id

    with pytest.raises(AgentRuntimeError) as exc:
        await run_agent(
            ag,
            context=_ctx(),
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-A", decisions={"tc-1": True}),
        )
    assert exc.value.code == "approval_invalid"
    assert executed == []
    assert store.threads["th-1"].status == "awaiting_approval"
    assert store.threads["th-1"].pending_approval_json is not None
    assert store.threads["th-1"].pending_approval_json["run_id"] == "run-B"


@pytest.mark.anyio
async def test_prep_failure_unwinds_claim_and_restores_pending_on_resume() -> None:
    store = _AtomicFakeStore()
    fail_deps = True

    def deps_factory(ctx: AiRequestContext) -> AiRequestContext:
        if fail_deps:
            raise ValueError("deps exploded")
        return ctx

    defn = AgentDefinition(
        id="a1",
        title="A1",
        agent=Agent(TestModel(custom_output_text="ok")),
        deps_factory=deps_factory,
    )
    with pytest.raises(ValueError, match="deps exploded"):
        await run_agent(defn, "hi", context=_ctx(), store=store, thread_id="th-1")
    assert store.threads["th-1"].status == "idle"

    # Also verify resume prep failure restores awaiting_approval + pending_approval_json.
    saved = {
        "run_id": "run-1",
        "turn_requests": 0,
        "turn_tokens": 0,
        "approvals": [{"tool_call_id": "tc-1", "tool_name": "t", "args": {}, "metadata": {}}],
    }
    store.threads["th-1"].status = "awaiting_approval"
    store.threads["th-1"].pending_approval_json = saved
    with pytest.raises(ValueError, match="deps exploded"):
        await run_agent(
            defn,
            context=_ctx(),
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-1", decisions={"tc-1": True}),
        )
    assert store.threads["th-1"].status == "awaiting_approval"
    assert store.threads["th-1"].pending_approval_json == saved

    fail_deps = False
    store.threads["th-1"].status = "idle"
    res = await run_agent(defn, "hi", context=_ctx(), store=store, thread_id="th-1")
    assert res.output == "ok"


@pytest.mark.anyio
async def test_stream_close_after_run_started_and_midstream_cancel_release_claim() -> None:
    store = _AtomicFakeStore()
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def slow_stream(_m: list[ModelMessage], _i: AgentInfo) -> AsyncIterator[str]:
        started.set()
        await blocker.wait()
        yield "never"

    ag: Agent[None, str] = Agent(FunctionModel(stream_function=slow_stream))

    # Case 1: close immediately after RUN_STARTED
    gen = stream_agent(
        ag, "hi", context=_ctx(), store=store, thread_id="th-1", cancel_poll_interval=0.01
    )
    first = await gen.__anext__()
    assert first["type"] == EVENT_RUN_STARTED
    await gen.aclose()
    assert store.threads["th-1"].status == "idle"

    # Case 2: cancel task mid-stream
    async def consume() -> None:
        async for _ in stream_agent(
            ag, "hi", context=_ctx(), store=store, thread_id="th-1", cancel_poll_interval=0.01
        ):
            pass

    task = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.threads["th-1"].status == "idle"


@pytest.mark.anyio
async def test_hitl_resume_carries_turn_usage_limits() -> None:
    store = _AtomicFakeStore()

    def model_fn(_m: list[ModelMessage], _i: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("publish", {"id": "p1"}, tool_call_id="tc-1")])

    ag: Agent[None, str] = Agent(FunctionModel(model_fn))

    @ag.tool
    async def publish(ctx: RunContext[None], id: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        return id

    paused = await run_agent(
        ag, "go", context=_ctx(), store=store, thread_id="th-1", max_requests=1
    )
    assert paused.status == "awaiting_approval"
    assert store.threads["th-1"].pending_approval_json is not None
    assert store.threads["th-1"].pending_approval_json["turn_requests"] == 1

    with pytest.raises(AgentRuntimeError) as exc:
        await run_agent(
            ag,
            context=_ctx(),
            store=store,
            thread_id="th-1",
            max_requests=1,
            resume=ApprovalDecision(run_id=paused.run_id, decisions={"tc-1": True}),
        )
    assert exc.value.code == "usage_limit_exceeded"


@pytest.mark.anyio
async def test_output_validator_agent_runs_and_streams_and_records_model_name() -> None:
    store = _AtomicFakeStore()
    ag: Agent[None, str] = Agent(TestModel(custom_output_text="hello"))

    @ag.output_validator
    def validate_out(_ctx: RunContext[None], out: str) -> str:
        return out.upper()

    result = await run_agent(ag, "hi", context=_ctx(), store=store, thread_id="th-1")
    assert result.output == "HELLO"
    assert result.model_name == "test"
    assert store.threads["th-1"].persisted_models == ["test"]

    # Also verify streaming works with @agent.output_validator.
    chunks = [
        c async for c in stream_agent(ag, "hi", context=_ctx(), store=store, thread_id="th-1")
    ]
    assert chunks[-1]["type"] == "RUN_FINISHED"

    # Approval-capable agent with output_validator and DeferredToolRequests in output_type.
    ag_hitl: Agent[None, str | DeferredToolRequests] = Agent(
        TestModel(custom_output_text="ok"), output_type=[str, DeferredToolRequests]
    )

    @ag_hitl.output_validator
    def validate_hitl(_ctx: RunContext[None], out: str | DeferredToolRequests) -> Any:
        return out

    res_hitl = await run_agent(ag_hitl, "hi", context=_ctx())
    assert res_hitl.output == "ok"
