"""Regression tests for resume disconnect unwind and fallback get_thread failure cleanup."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic_ai import Agent, ApprovalRequired, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import AiRequestContext, ApprovalDecision
from sm_ai.streaming.tanstack import EVENT_RUN_STARTED


@dataclass
class _ThreadState:
    id: str
    status: str = "idle"
    pending_approval_json: dict[str, Any] | None = None
    history: list[ModelMessage] = field(default_factory=list)


class _NoneClaimStore:
    """Custom store whose ``claim_run`` returns ``None`` and optionally fails post-claim read."""

    def __init__(self) -> None:
        self.threads: dict[str, _ThreadState] = {"th-1": _ThreadState(id="th-1")}
        self.fail_get_after_claim: bool = False
        self._claimed_once: bool = False

    async def get_thread(self, thread_id: str) -> _ThreadState | None:
        if self.fail_get_after_claim and self._claimed_once:
            self.fail_get_after_claim = False
            raise ConnectionError("transient store read failure")
        return self.threads.get(thread_id)

    async def claim_run(self, thread_id: str, *, expect_status: str = "idle") -> None:
        th = self.threads[thread_id]
        if th.status != expect_status:
            raise RuntimeError("thread busy")
        th.status = "running"
        self._claimed_once = True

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


def _make_hitl_agent(executed: list[str]) -> Agent[None, str]:
    step = 0

    def model_fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        if step == 1:
            return ModelResponse(
                parts=[ToolCallPart("publish", {"id": "p1"}, tool_call_id="tc-pub")]
            )
        return ModelResponse(parts=[TextPart("Published.")])

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal step
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(name="publish", json_args='{"id":"p1"}', tool_call_id="tc-pub")
            }
        else:
            yield "Published."

    ag: Agent[None, str] = Agent(FunctionModel(model_fn, stream_function=stream_fn))

    @ag.tool
    async def publish(ctx: RunContext[None], id: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired(metadata={"action": "publish"})
        executed.append(id)
        return f"published:{id}"

    return ag


@pytest.mark.anyio
async def test_resume_stream_close_after_run_started_restores_pending_and_retry_succeeds() -> None:
    executed: list[str] = []
    store = _NoneClaimStore()
    agent = _make_hitl_agent(executed)
    ctx = AiRequestContext(tenant_id="t1", user_id="u1")

    paused = await run_agent(
        agent, "publish p1", context=ctx, store=store, thread_id="th-1", run_id="run-1"
    )
    assert paused.status == "awaiting_approval"
    original_pending = store.threads["th-1"].pending_approval_json
    assert original_pending is not None

    # Resume via stream and disconnect immediately after RUN_STARTED.
    gen = stream_agent(
        agent,
        context=ctx,
        store=store,
        thread_id="th-1",
        resume=ApprovalDecision(run_id="run-1", decisions={"tc-pub": True}),
    )
    first = await gen.__anext__()
    assert first["type"] == EVENT_RUN_STARTED
    await gen.aclose()

    # Pending approval must be restored and tool must not have executed.
    assert executed == []
    assert store.threads["th-1"].status == "awaiting_approval"
    assert store.threads["th-1"].pending_approval_json == original_pending

    # Retrying the same resume succeeds cleanly.
    resumed = await run_agent(
        agent,
        context=ctx,
        store=store,
        thread_id="th-1",
        resume=ApprovalDecision(run_id="run-1", decisions={"tc-pub": True}),
    )
    assert resumed.status == "completed"
    assert resumed.output == "Published."
    assert executed == ["p1"]
    assert store.threads["th-1"].status == "idle"


@pytest.mark.anyio
async def test_fallback_get_thread_connection_error_unwinds_claim_and_stays_resumable() -> None:
    executed: list[str] = []
    store = _NoneClaimStore()
    agent = _make_hitl_agent(executed)
    ctx = AiRequestContext(tenant_id="t1", user_id="u1")

    paused = await run_agent(
        agent, "publish p1", context=ctx, store=store, thread_id="th-1", run_id="run-2"
    )
    assert paused.status == "awaiting_approval"
    original_pending = store.threads["th-1"].pending_approval_json
    assert original_pending is not None

    # Simulate transient failure on the fallback get_thread() read right after claim_run().
    store._claimed_once = False
    store.fail_get_after_claim = True
    with pytest.raises(ConnectionError, match="transient store read failure"):
        await run_agent(
            agent,
            context=ctx,
            store=store,
            thread_id="th-1",
            resume=ApprovalDecision(run_id="run-2", decisions={"tc-pub": True}),
        )

    assert executed == []
    assert store.threads["th-1"].status == "awaiting_approval"
    assert store.threads["th-1"].pending_approval_json == original_pending

    # Thread remains resumable and completes on retry.
    resumed = await run_agent(
        agent,
        context=ctx,
        store=store,
        thread_id="th-1",
        resume=ApprovalDecision(run_id="run-2", decisions={"tc-pub": True}),
    )
    assert resumed.status == "completed"
    assert resumed.output == "Published."
    assert executed == ["p1"]
    assert store.threads["th-1"].status == "idle"
