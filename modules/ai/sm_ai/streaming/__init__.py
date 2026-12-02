"""TanStack AI / AG-UI SSE streaming encoder and turn payload parsing."""

from __future__ import annotations

from sm_ai.streaming.payload import ParsedTurn, PayloadValidationError, parse_turn_payload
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

__all__ = [
    "EVENT_CUSTOM",
    "EVENT_RUN_ERROR",
    "EVENT_RUN_FINISHED",
    "EVENT_RUN_STARTED",
    "EVENT_TEXT_MESSAGE_CONTENT",
    "EVENT_TEXT_MESSAGE_END",
    "EVENT_TEXT_MESSAGE_START",
    "EVENT_TOOL_CALL_ARGS",
    "EVENT_TOOL_CALL_END",
    "EVENT_TOOL_CALL_RESULT",
    "EVENT_TOOL_CALL_START",
    "TOOL_APPROVAL_EVENT_NAME",
    "ParsedTurn",
    "PayloadValidationError",
    "TanStackEventEncoder",
    "encode_stream",
    "parse_turn_payload",
]
