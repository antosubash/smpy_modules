"""UI formatting helpers for persisted AI threads, messages, and pending approvals."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sm_ai.threads.protocol import MessageRecord, PendingApproval


def format_pending_approvals(pending: PendingApproval | None) -> list[dict[str, Any]]:
    """Format server-owned pending approvals as TanStack AI interrupt descriptors."""
    if pending is None:
        return []
    return [
        {
            "interruptId": f"{pending.run_id}:{tc.tool_call_id}",
            "toolCallId": tc.tool_call_id,
            "toolName": tc.tool_name,
            "args": dict(tc.args),
            "metadata": dict(tc.metadata),
            "runId": pending.run_id,
        }
        for tc in pending.tool_calls
    ]


def _extract_ui_parts(payload: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]], str]:
    kind = str(payload.get("kind") or "")
    raw_parts = payload.get("parts") or ()
    role = "assistant" if kind == "response" else "user"
    ui_parts: list[dict[str, Any]] = []
    text_chunks: list[str] = []

    for part in raw_parts:
        if not isinstance(part, Mapping):
            continue
        pkind = str(part.get("part_kind") or "")
        if pkind == "user-prompt":
            content = part.get("content")
            if isinstance(content, str):
                ui_parts.append({"type": "text", "content": content})
                text_chunks.append(content)
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, str):
                        ui_parts.append({"type": "text", "content": item})
                        text_chunks.append(item)
                    elif isinstance(item, Mapping):
                        ui_parts.append(dict(item))
        elif pkind == "text":
            text = str(part.get("content") or "")
            ui_parts.append({"type": "text", "content": text})
            text_chunks.append(text)
        elif pkind == "tool-call":
            ui_parts.append(
                {
                    "type": "tool-call",
                    "toolCallId": str(part.get("tool_call_id") or ""),
                    "toolName": str(part.get("tool_name") or ""),
                    "args": part.get("args"),
                }
            )
        elif pkind == "tool-return":
            role = "tool" if not text_chunks else role
            ui_parts.append(
                {
                    "type": "tool-result",
                    "toolCallId": str(part.get("tool_call_id") or ""),
                    "toolName": str(part.get("tool_name") or ""),
                    "content": part.get("content"),
                }
            )
    return role, ui_parts, "\n".join(text_chunks)


def format_ui_messages(records: Sequence[MessageRecord]) -> list[dict[str, Any]]:
    """Convert persisted ``MessageRecord`` rows into UI-friendly message objects."""
    formatted: list[dict[str, Any]] = []
    for rec in records:
        role, parts, content = _extract_ui_parts(rec.payload)
        formatted.append(
            {
                "id": rec.id,
                "seq": rec.seq,
                "run_id": rec.run_id,
                "role": role,
                "content": content,
                "parts": parts,
                "input_tokens": rec.input_tokens,
                "output_tokens": rec.output_tokens,
                "model_name": rec.model_name,
                "created_at": rec.created_at.isoformat(),
            }
        )
    return formatted
