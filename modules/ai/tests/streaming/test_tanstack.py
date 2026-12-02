"""Tests for TanStack AI / AG-UI SSE event encoder and keepalive stream."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sm_ai.streaming.tanstack import (
    EVENT_CUSTOM,
    EVENT_RUN_ERROR,
    EVENT_RUN_FINISHED,
    EVENT_RUN_STARTED,
    EVENT_TEXT_MESSAGE_CONTENT,
    EVENT_TEXT_MESSAGE_END,
    EVENT_TEXT_MESSAGE_START,
    EVENT_TOOL_CALL_ARGS,
    EVENT_TOOL_CALL_END,
    EVENT_TOOL_CALL_RESULT,
    EVENT_TOOL_CALL_START,
    TOOL_APPROVAL_EVENT_NAME,
    TanStackEventEncoder,
    encode_stream,
)


def test_encoder_builds_agui_chunks_and_sse_frames() -> None:
    chunks = [
        TanStackEventEncoder.run_started(thread_id="t1", run_id="r1"),
        TanStackEventEncoder.text_message_start(message_id="m1"),
        TanStackEventEncoder.text_message_content(message_id="m1", delta="Hello"),
        TanStackEventEncoder.text_message_end(message_id="m1"),
        TanStackEventEncoder.tool_call_start(tool_call_id="tc1", tool_name="zoom"),
        TanStackEventEncoder.tool_call_args(tool_call_id="tc1", delta='{"z":12}'),
        TanStackEventEncoder.tool_call_end(tool_call_id="tc1"),
        TanStackEventEncoder.tool_call_result(
            message_id="m2", tool_call_id="tc1", content={"ok": True}
        ),
        TanStackEventEncoder.tool_approval_interrupt(
            interrupt_id="r1:tc2",
            tool_call_id="tc2",
            tool_name="delete_item",
            args={"id": 7},
            run_id="r1",
        ),
        TanStackEventEncoder.run_finished(
            thread_id="t1", run_id="r1", prompt_tokens=10, completion_tokens=5
        ),
        TanStackEventEncoder.run_error(code="ai_error", message="boom"),
    ]
    assert [c["type"] for c in chunks] == [
        EVENT_RUN_STARTED,
        EVENT_TEXT_MESSAGE_START,
        EVENT_TEXT_MESSAGE_CONTENT,
        EVENT_TEXT_MESSAGE_END,
        EVENT_TOOL_CALL_START,
        EVENT_TOOL_CALL_ARGS,
        EVENT_TOOL_CALL_END,
        EVENT_TOOL_CALL_RESULT,
        EVENT_CUSTOM,
        EVENT_RUN_FINISHED,
        EVENT_RUN_ERROR,
    ]
    assert chunks[8]["name"] == TOOL_APPROVAL_EVENT_NAME
    assert chunks[8]["value"]["toolCallId"] == "tc2"
    assert chunks[9]["usage"] == {"promptTokens": 10, "completionTokens": 5, "totalTokens": 15}

    frame = TanStackEventEncoder.encode_sse(chunks[0])
    assert frame.startswith("data: ")
    assert frame.endswith("\n\n")
    decoded = json.loads(frame[len("data: ") :])
    assert decoded["type"] == EVENT_RUN_STARTED
    assert decoded["threadId"] == "t1"
    assert decoded["runId"] == "r1"


@pytest.mark.anyio
async def test_encode_stream_emits_keepalive_without_cancelling_producer() -> None:
    async def slow_chunks() -> AsyncIterator[dict[str, Any]]:
        yield TanStackEventEncoder.run_started(thread_id="t1", run_id="r1")
        await asyncio.sleep(0.08)
        yield TanStackEventEncoder.run_finished(thread_id="t1", run_id="r1")

    frames: list[str] = []
    async for frame in encode_stream(slow_chunks(), keepalive_seconds=0.025):
        frames.append(frame)

    pings = [f for f in frames if f == ": ping\n\n"]
    data_frames = [json.loads(f[len("data: ") :]) for f in frames if f.startswith("data: ")]
    assert len(pings) >= 1
    assert [d["type"] for d in data_frames] == [EVENT_RUN_STARTED, EVENT_RUN_FINISHED]


@pytest.mark.anyio
async def test_encode_stream_with_keepalive_disabled_empty_and_nonempty() -> None:
    async def empty_chunks() -> AsyncIterator[dict[str, Any]]:
        if False:  # pragma: no cover - empty async generator
            yield {}

    async def one_chunk() -> AsyncIterator[dict[str, Any]]:
        yield TanStackEventEncoder.run_started(thread_id="t1", run_id="r1")

    empty_frames = [f async for f in encode_stream(empty_chunks(), keepalive_seconds=0)]
    assert empty_frames == []

    nonempty_frames = [f async for f in encode_stream(one_chunk(), keepalive_seconds=0)]
    assert len(nonempty_frames) == 1
    assert json.loads(nonempty_frames[0][len("data: ") :])["type"] == EVENT_RUN_STARTED
