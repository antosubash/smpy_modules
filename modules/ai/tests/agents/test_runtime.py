"""Tests for run_agent and stream_agent: streaming, custom events, limits, cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic_ai import Agent, BinaryContent, CancellationToken, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.test import TestModel
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    AiRequestContext,
    AttachmentInput,
    CustomEventEmitter,
)
from sm_ai.streaming.tanstack import (
    EVENT_CUSTOM,
    EVENT_RUN_ERROR,
    EVENT_RUN_FINISHED,
    EVENT_RUN_STARTED,
    EVENT_TEXT_MESSAGE_CONTENT,
    EVENT_TEXT_MESSAGE_END,
    EVENT_TEXT_MESSAGE_START,
    EVENT_TOOL_CALL_RESULT,
    EVENT_TOOL_CALL_START,
)


@dataclass
class _FakeThread:
    id: str
    status: str = "idle"
    pending_approval_json: dict[str, Any] | None = None
    cancel_requested: bool = False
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

    async def is_cancel_requested(self, thread_id: str) -> bool:
        return self.threads[thread_id].cancel_requested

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


@pytest.mark.anyio
async def test_stream_agent_emits_text_tool_and_custom_events() -> None:
    step = 0

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal step
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(
                    name="highlight_parcel",
                    json_args='{"parcel_id": 7}',
                    tool_call_id="tc-1",
                )
            }
        else:
            yield "Highlighted "
            yield "parcel 7."

    agent: Agent[AiRequestContext, str] = Agent(FunctionModel(stream_function=stream_fn))

    @agent.tool
    async def highlight_parcel(ctx: RunContext[AiRequestContext], parcel_id: int) -> str:
        assert ctx.deps.custom_events is not None
        await ctx.deps.custom_events.emit("map.highlight", {"parcel_id": parcel_id})
        return f"highlighted:{parcel_id}"

    defn = AgentDefinition(
        id="geo.map",
        title="Map Helper",
        agent=agent,
        deps_factory=lambda c: c,
    )
    chunks = [
        c
        async for c in stream_agent(
            defn, "highlight 7", context=_ctx(), custom_events=CustomEventEmitter()
        )
    ]
    types = [c["type"] for c in chunks]
    assert types[0] == EVENT_RUN_STARTED
    assert EVENT_TOOL_CALL_START in types
    assert EVENT_TOOL_CALL_RESULT in types
    assert EVENT_TEXT_MESSAGE_START in types
    assert EVENT_TEXT_MESSAGE_CONTENT in types
    assert EVENT_TEXT_MESSAGE_END in types
    assert types[-1] == EVENT_RUN_FINISHED

    custom = [c for c in chunks if c["type"] == EVENT_CUSTOM and c["name"] == "map.highlight"]
    assert len(custom) == 1
    assert custom[0]["value"] == {"parcel_id": 7}


@pytest.mark.anyio
async def test_usage_limit_and_busy_thread_and_cancellation() -> None:
    def looping_model(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("ping", {}, tool_call_id="tc-loop")])

    async def looping_stream(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[DeltaToolCalls]:
        yield {0: DeltaToolCall(name="ping", json_args="{}", tool_call_id="tc-loop")}

    loop_agent: Agent[None, str] = Agent(
        FunctionModel(looping_model, stream_function=looping_stream)
    )

    @loop_agent.tool_plain
    def ping() -> str:
        return "pong"

    with pytest.raises(AgentRuntimeError) as exc_limit:
        await run_agent(loop_agent, "loop", context=_ctx(), max_requests=1)
    assert exc_limit.value.code == "usage_limit_exceeded"

    err_chunks = [
        c async for c in stream_agent(loop_agent, "loop", context=_ctx(), max_requests=1)
    ]
    assert err_chunks[-1]["type"] == EVENT_RUN_ERROR
    assert err_chunks[-1]["code"] == "usage_limit_exceeded"

    busy_store = _FakeThreadStore()
    busy_store.threads["th-1"].status = "running"
    with pytest.raises(AgentRuntimeError) as exc_busy:
        await run_agent(
            Agent(TestModel()), "hi", context=_ctx(), store=busy_store, thread_id="th-1"
        )
    assert exc_busy.value.code == "thread_busy"

    cancel_store = _FakeThreadStore()
    started = asyncio.Event()
    slow_agent: Agent[None, str] = Agent(TestModel())

    @slow_agent.tool_plain
    async def slow_op() -> str:
        started.set()
        await asyncio.sleep(5.0)
        return "never"

    async def trigger_cancel() -> None:
        await started.wait()
        cancel_store.threads["th-1"].cancel_requested = True

    cancel_task = asyncio.create_task(trigger_cancel())
    try:
        with pytest.raises(AgentRuntimeError) as exc_cancel:
            await run_agent(
                slow_agent,
                "go",
                context=_ctx(),
                store=cancel_store,
                thread_id="th-1",
                cancel_poll_interval=0.02,
            )
        assert exc_cancel.value.code == "cancelled"
        assert cancel_store.threads["th-1"].status == "idle"
    finally:
        await cancel_task

    token = CancellationToken()
    token.cancel()
    with pytest.raises(AgentRuntimeError) as exc_pre:
        await run_agent(
            Agent(TestModel()), "hi", context=_ctx(), cancellation_token=token
        )
    assert exc_pre.value.code == "cancelled"


@pytest.mark.anyio
async def test_run_agent_resolves_ref_attachments_and_passes_binary_content() -> None:
    seen_binary: list[BinaryContent] = []

    def model_fn(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        for msg in messages:
            for part in getattr(msg, "parts", ()):
                content = getattr(part, "content", None)
                if isinstance(content, Sequence) and not isinstance(content, (str, bytes)):
                    for item in content:
                        if isinstance(item, BinaryContent):
                            seen_binary.append(item)
        return ModelResponse(parts=[TextPart("saw image")])

    async def resolver(_ctx: AiRequestContext, ref: str) -> BinaryContent:
        return BinaryContent(data=f"img:{ref}".encode(), media_type="image/png")

    defn = AgentDefinition(
        id="geo.vision",
        title="Vision",
        agent=Agent(FunctionModel(model_fn)),
        deps_factory=lambda _c: None,
        attachment_resolver=resolver,
    )
    res = await run_agent(
        defn,
        "describe",
        context=_ctx(),
        attachments=[AttachmentInput(kind="ref", ref="tile:99")],
    )
    assert res.output == "saw image"
    assert len(seen_binary) == 1
    assert seen_binary[0].data == b"img:tile:99"
    assert seen_binary[0].media_type == "image/png"
