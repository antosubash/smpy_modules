"""Zero-dependency TanStack AI / AG-UI Server-Sent Events encoder."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator, Mapping
from typing import Any, Final

EVENT_RUN_STARTED: Final = "RUN_STARTED"
EVENT_TEXT_MESSAGE_START: Final = "TEXT_MESSAGE_START"
EVENT_TEXT_MESSAGE_CONTENT: Final = "TEXT_MESSAGE_CONTENT"
EVENT_TEXT_MESSAGE_END: Final = "TEXT_MESSAGE_END"
EVENT_TOOL_CALL_START: Final = "TOOL_CALL_START"
EVENT_TOOL_CALL_ARGS: Final = "TOOL_CALL_ARGS"
EVENT_TOOL_CALL_END: Final = "TOOL_CALL_END"
EVENT_TOOL_CALL_RESULT: Final = "TOOL_CALL_RESULT"
EVENT_CUSTOM: Final = "CUSTOM"
EVENT_RUN_FINISHED: Final = "RUN_FINISHED"
EVENT_RUN_ERROR: Final = "RUN_ERROR"

TOOL_APPROVAL_EVENT_NAME: Final = "tool-approval"
DEFAULT_KEEPALIVE_SECONDS: Final = 15.0


def _now_ms() -> int:
    return int(time.time() * 1000)


class TanStackEventEncoder:
    """Builds and SSE-encodes TanStack AI (AG-UI) ``StreamChunk`` payloads."""

    @staticmethod
    def run_started(*, thread_id: str, run_id: str) -> dict[str, Any]:
        return {
            "type": EVENT_RUN_STARTED,
            "threadId": thread_id,
            "runId": run_id,
            "timestamp": _now_ms(),
        }

    @staticmethod
    def text_message_start(*, message_id: str, role: str = "assistant") -> dict[str, Any]:
        return {
            "type": EVENT_TEXT_MESSAGE_START,
            "messageId": message_id,
            "role": role,
            "timestamp": _now_ms(),
        }

    @staticmethod
    def text_message_content(*, message_id: str, delta: str) -> dict[str, Any]:
        return {
            "type": EVENT_TEXT_MESSAGE_CONTENT,
            "messageId": message_id,
            "delta": delta,
            "timestamp": _now_ms(),
        }

    @staticmethod
    def text_message_end(*, message_id: str) -> dict[str, Any]:
        return {
            "type": EVENT_TEXT_MESSAGE_END,
            "messageId": message_id,
            "timestamp": _now_ms(),
        }

    @staticmethod
    def tool_call_start(
        *, tool_call_id: str, tool_name: str, parent_message_id: str | None = None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": EVENT_TOOL_CALL_START,
            "toolCallId": tool_call_id,
            "toolCallName": tool_name,
            "timestamp": _now_ms(),
        }
        if parent_message_id is not None:
            payload["parentMessageId"] = parent_message_id
        return payload

    @staticmethod
    def tool_call_args(*, tool_call_id: str, delta: str) -> dict[str, Any]:
        return {
            "type": EVENT_TOOL_CALL_ARGS,
            "toolCallId": tool_call_id,
            "delta": delta,
            "timestamp": _now_ms(),
        }

    @staticmethod
    def tool_call_end(*, tool_call_id: str) -> dict[str, Any]:
        return {
            "type": EVENT_TOOL_CALL_END,
            "toolCallId": tool_call_id,
            "timestamp": _now_ms(),
        }

    @staticmethod
    def tool_call_result(
        *, message_id: str, tool_call_id: str, content: Any
    ) -> dict[str, Any]:
        serialized = content if isinstance(content, str) else json.dumps(content, default=str)
        return {
            "type": EVENT_TOOL_CALL_RESULT,
            "messageId": message_id,
            "toolCallId": tool_call_id,
            "content": serialized,
            "role": "tool",
            "timestamp": _now_ms(),
        }

    @staticmethod
    def custom(*, name: str, value: Any = None) -> dict[str, Any]:
        return {
            "type": EVENT_CUSTOM,
            "name": name,
            "value": value,
            "timestamp": _now_ms(),
        }

    @classmethod
    def tool_approval_interrupt(
        cls,
        *,
        interrupt_id: str,
        tool_call_id: str,
        tool_name: str,
        args: dict[str, Any],
        run_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return cls.custom(
            name=TOOL_APPROVAL_EVENT_NAME,
            value={
                "interruptId": interrupt_id,
                "toolCallId": tool_call_id,
                "toolName": tool_name,
                "args": args,
                "runId": run_id,
                "metadata": metadata or {},
            },
        )

    @staticmethod
    def run_finished(
        *,
        thread_id: str,
        run_id: str,
        finish_reason: str = "stop",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> dict[str, Any]:
        return {
            "type": EVENT_RUN_FINISHED,
            "threadId": thread_id,
            "runId": run_id,
            "finishReason": finish_reason,
            "usage": {
                "promptTokens": prompt_tokens,
                "completionTokens": completion_tokens,
                "totalTokens": prompt_tokens + completion_tokens,
            },
            "timestamp": _now_ms(),
        }

    @staticmethod
    def run_error(*, code: str, message: str) -> dict[str, Any]:
        return {
            "type": EVENT_RUN_ERROR,
            "code": code,
            "message": message,
            "timestamp": _now_ms(),
        }

    @staticmethod
    def encode_sse(chunk: Mapping[str, Any]) -> str:
        """Encode one chunk dict as a standard SSE ``data:`` frame."""
        return f"data: {json.dumps(chunk, separators=(',', ':'), ensure_ascii=False)}\n\n"

    @staticmethod
    def format_keepalive() -> str:
        """SSE comment frame keeping reverse proxies open during long tool calls."""
        return ": ping\n\n"


async def encode_stream(
    chunks: AsyncIterator[Mapping[str, Any]],
    *,
    keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
) -> AsyncIterator[str]:
    """Encode an async stream of chunks into SSE frames with periodic keep-alives.

    Uses ``asyncio.wait`` rather than ``asyncio.wait_for`` so a keep-alive
    timeout never cancels the underlying producer coroutine.
    """
    iterator = chunks.__aiter__()

    async def _next_chunk() -> Mapping[str, Any]:
        return await iterator.__anext__()

    next_task: asyncio.Task[Mapping[str, Any]] | None = None
    try:
        while True:
            if next_task is None:
                next_task = asyncio.create_task(_next_chunk())
            if keepalive_seconds > 0:
                done, _ = await asyncio.wait({next_task}, timeout=keepalive_seconds)
                if not done:
                    yield TanStackEventEncoder.format_keepalive()
                    continue
            else:
                await next_task
            try:
                chunk = next_task.result()
            except StopAsyncIteration:
                next_task = None
                break
            next_task = None
            yield TanStackEventEncoder.encode_sse(chunk)
    finally:
        if next_task is not None and not next_task.done():
            next_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                await next_task
        aclose: Any = getattr(iterator, "aclose", None)
        if aclose is not None:
            await aclose()
