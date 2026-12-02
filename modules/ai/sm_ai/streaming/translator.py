"""Stateful translator from Pydantic AI stream events to TanStack AI AG-UI chunks."""

from __future__ import annotations

import json
from typing import Any

from pydantic_ai.messages import (
    DeferredToolRequestsEvent,
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolCallPartDelta,
    ToolReturnPart,
)

from sm_ai.agents._runtime_helpers import extract_pending_approvals
from sm_ai.streaming.tanstack import TanStackEventEncoder


class StreamEventTranslator:
    """Translates Pydantic AI ``AgentStreamEvent`` instances into AG-UI chunks."""

    def __init__(self, *, run_id: str) -> None:
        self._run_id = run_id
        self._msg_seq = 0
        self._text_msg_ids: dict[int, str] = {}
        self._tool_call_ids: dict[int, str] = {}

    def _next_message_id(self) -> str:
        self._msg_seq += 1
        return f"{self._run_id}-msg-{self._msg_seq}"

    def translate(self, event: Any) -> list[dict[str, Any]]:
        if isinstance(event, PartStartEvent):
            return self._on_part_start(event)
        if isinstance(event, PartDeltaEvent):
            return self._on_part_delta(event)
        if isinstance(event, PartEndEvent):
            return self._on_part_end(event)
        if isinstance(event, FunctionToolResultEvent):
            return self._on_tool_result(event)
        if isinstance(event, DeferredToolRequestsEvent):
            return self._on_deferred(event)
        return []

    def _on_part_start(self, event: PartStartEvent) -> list[dict[str, Any]]:
        part = event.part
        if isinstance(part, TextPart):
            msg_id = self._next_message_id()
            self._text_msg_ids[event.index] = msg_id
            chunks = [TanStackEventEncoder.text_message_start(message_id=msg_id)]
            if part.content:
                chunks.append(
                    TanStackEventEncoder.text_message_content(
                        message_id=msg_id, delta=part.content
                    )
                )
            return chunks
        if isinstance(part, ToolCallPart):
            self._tool_call_ids[event.index] = part.tool_call_id
            chunks = [
                TanStackEventEncoder.tool_call_start(
                    tool_call_id=part.tool_call_id, tool_name=part.tool_name
                )
            ]
            if part.args:
                args_str = part.args if isinstance(part.args, str) else json.dumps(part.args)
                chunks.append(
                    TanStackEventEncoder.tool_call_args(
                        tool_call_id=part.tool_call_id, delta=args_str
                    )
                )
            return chunks
        return []

    def _on_part_delta(self, event: PartDeltaEvent) -> list[dict[str, Any]]:
        delta = event.delta
        if isinstance(delta, TextPartDelta) and delta.content_delta:
            msg_id = self._text_msg_ids.get(event.index)
            if msg_id is None:
                msg_id = self._next_message_id()
                self._text_msg_ids[event.index] = msg_id
            return [
                TanStackEventEncoder.text_message_content(
                    message_id=msg_id, delta=delta.content_delta
                )
            ]
        if isinstance(delta, ToolCallPartDelta) and delta.args_delta:
            tc_id = delta.tool_call_id or self._tool_call_ids.get(event.index, "")
            if tc_id:
                args_delta = (
                    delta.args_delta
                    if isinstance(delta.args_delta, str)
                    else json.dumps(delta.args_delta)
                )
                return [
                    TanStackEventEncoder.tool_call_args(
                        tool_call_id=tc_id, delta=args_delta
                    )
                ]
        return []

    def _on_part_end(self, event: PartEndEvent) -> list[dict[str, Any]]:
        part = event.part
        if isinstance(part, TextPart):
            msg_id = self._text_msg_ids.pop(event.index, None)
            if msg_id is not None:
                return [TanStackEventEncoder.text_message_end(message_id=msg_id)]
        if isinstance(part, ToolCallPart):
            tc_id = self._tool_call_ids.pop(event.index, part.tool_call_id)
            return [TanStackEventEncoder.tool_call_end(tool_call_id=tc_id)]
        return []

    def _on_tool_result(self, event: FunctionToolResultEvent) -> list[dict[str, Any]]:
        part = event.part
        if isinstance(part, ToolReturnPart):
            return [
                TanStackEventEncoder.tool_call_result(
                    message_id=self._next_message_id(),
                    tool_call_id=part.tool_call_id,
                    content=part.content,
                )
            ]
        return []

    def _on_deferred(self, event: DeferredToolRequestsEvent) -> list[dict[str, Any]]:
        items = extract_pending_approvals(event.requests, run_id=self._run_id)
        return [
            TanStackEventEncoder.tool_approval_interrupt(
                interrupt_id=item.interrupt_id,
                tool_call_id=item.tool_call_id,
                tool_name=item.tool_name,
                args=item.args,
                run_id=self._run_id,
                metadata=item.metadata,
            )
            for item in items
        ]
