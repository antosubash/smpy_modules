"""Request payload parser for both TanStack AI ``useChat`` and minimal turn bodies.

Security invariant: client-supplied prior message history is NEVER trusted.
When a ``useChat`` body contains ``messages[]``, all messages before the final
user message are discarded and counted in ``discarded_client_messages``; the
server always loads authoritative history from ``ThreadStore``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sm_ai.agents.types import ApprovalDecision, AttachmentInput


class PayloadValidationError(ValueError):
    """Raised when a turn request body is malformed or missing required fields."""


@dataclass(frozen=True, slots=True)
class ParsedTurn:
    """Normalized turn input extracted from either ``useChat`` or minimal payloads."""

    content: str | None = None
    attachments: tuple[AttachmentInput, ...] = ()
    resume: ApprovalDecision | None = None
    request_metadata: dict[str, Any] = field(default_factory=dict)
    discarded_client_messages: int = 0


def _parse_attachment(raw: Any) -> AttachmentInput:
    if not isinstance(raw, dict):
        raise PayloadValidationError("Each attachment must be a JSON object.")
    kind = str(raw.get("type") or raw.get("kind") or "").strip().lower()
    if kind == "ref":
        ref = str(raw.get("ref") or "").strip()
        if not ref:
            raise PayloadValidationError("Reference attachment requires a non-empty 'ref'.")
        return AttachmentInput(kind="ref", ref=ref, filename=_opt_str(raw.get("filename")))
    if kind in ("inline", "image"):
        media_type = str(
            raw.get("media_type") or raw.get("mediaType") or raw.get("mimeType") or ""
        ).strip()
        data = str(raw.get("data") or raw.get("data_base64") or raw.get("source") or "").strip()
        return AttachmentInput(
            kind="inline",
            media_type=media_type,
            data_base64=data,
            filename=_opt_str(raw.get("filename")),
        )
    raise PayloadValidationError(f"Unsupported attachment type: {kind!r}.")


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_resume(raw: Any) -> ApprovalDecision:
    if not isinstance(raw, dict):
        raise PayloadValidationError("'resume' must be a JSON object.")
    run_id = str(raw.get("run_id") or raw.get("runId") or "").strip()
    if not run_id:
        raise PayloadValidationError("'resume' requires a non-empty 'run_id' / 'runId'.")

    decisions: dict[str, bool] = {}
    denial_reasons: dict[str, str] = {}
    override_args: dict[str, dict[str, Any]] = {}

    raw_decisions = raw.get("decisions")
    raw_approvals = raw.get("approvals")
    if isinstance(raw_decisions, dict):
        for tc_id, approved in raw_decisions.items():
            if not isinstance(approved, bool):
                raise PayloadValidationError(
                    f"Approval decision for {tc_id!r} must be a boolean."
                )
            decisions[str(tc_id)] = approved
    elif isinstance(raw_approvals, list):
        for entry in raw_approvals:
            if not isinstance(entry, dict):
                raise PayloadValidationError("Each approval entry must be an object.")
            tc_id = str(entry.get("tool_call_id") or entry.get("toolCallId") or "").strip()
            approved = entry.get("approved")
            if not tc_id or not isinstance(approved, bool):
                raise PayloadValidationError(
                    "Each approval entry requires 'toolCallId' and boolean 'approved'."
                )
            decisions[tc_id] = approved
            if isinstance(entry.get("reason"), str) and entry["reason"].strip():
                denial_reasons[tc_id] = entry["reason"].strip()
            if isinstance(entry.get("override_args"), dict):
                override_args[tc_id] = dict(entry["override_args"])
    elif "toolCallId" in raw or "tool_call_id" in raw:
        tc_id = str(raw.get("tool_call_id") or raw.get("toolCallId") or "").strip()
        approved = raw.get("approved")
        if not tc_id or not isinstance(approved, bool):
            raise PayloadValidationError(
                "'resume' requires 'toolCallId' and boolean 'approved'."
            )
        decisions[tc_id] = approved
        if isinstance(raw.get("reason"), str) and raw["reason"].strip():
            denial_reasons[tc_id] = raw["reason"].strip()
    else:
        raise PayloadValidationError(
            "'resume' must include 'decisions', 'approvals', or 'toolCallId'+'approved'."
        )

    if not decisions:
        raise PayloadValidationError("'resume' must include at least one approval decision.")

    if isinstance(raw.get("denial_reasons"), dict):
        for tc_id, reason in raw["denial_reasons"].items():
            if isinstance(reason, str) and reason.strip():
                denial_reasons[str(tc_id)] = reason.strip()
    if isinstance(raw.get("override_args"), dict):
        for tc_id, args in raw["override_args"].items():
            if isinstance(args, dict):
                override_args[str(tc_id)] = dict(args)

    return ApprovalDecision(
        run_id=run_id,
        decisions=decisions,
        denial_reasons=denial_reasons,
        override_args=override_args,
    )


def _extract_from_message(msg: Any) -> tuple[str, list[AttachmentInput]]:
    if not isinstance(msg, dict):
        raise PayloadValidationError("Last message in 'messages' must be an object.")
    role = str(msg.get("role") or "").strip().lower()
    if role != "user":
        raise PayloadValidationError("Last message in 'messages' must have role 'user'.")

    text_chunks: list[str] = []
    attachments: list[AttachmentInput] = []

    raw_content = msg.get("content")
    if isinstance(raw_content, str):
        text_chunks.append(raw_content)
    elif isinstance(raw_content, list):
        _extract_parts(raw_content, text_chunks, attachments)

    raw_parts = msg.get("parts")
    if isinstance(raw_parts, list):
        _extract_parts(raw_parts, text_chunks, attachments)

    raw_attachments = msg.get("attachments")
    if isinstance(raw_attachments, list):
        attachments.extend(_parse_attachment(item) for item in raw_attachments)

    return "\n".join(chunk for chunk in text_chunks if chunk).strip(), attachments


def _extract_parts(
    parts: list[Any], text_chunks: list[str], attachments: list[AttachmentInput]
) -> None:
    for part in parts:
        if not isinstance(part, dict):
            continue
        part_type = str(part.get("type") or "").strip().lower()
        if part_type == "text":
            text = part.get("content") if "content" in part else part.get("text")
            if isinstance(text, str):
                text_chunks.append(text)
        elif part_type in ("image", "inline", "ref"):
            attachments.append(_parse_attachment(part))


def _extract_metadata(body: dict[str, Any]) -> dict[str, Any]:
    raw = body.get("request_metadata")
    if isinstance(raw, dict):
        return dict(raw)
    data = body.get("data")
    if isinstance(data, dict):
        return dict(data)
    return {}


def parse_turn_payload(body: dict[str, Any]) -> ParsedTurn:
    """Parse a turn body from either ``@tanstack/ai-react`` ``useChat`` or minimal API.

    In ``useChat`` mode (``messages`` present), every message except the final user
    message is discarded so clients can never spoof server-owned thread history.
    """
    if not isinstance(body, dict):
        raise PayloadValidationError("Request body must be a JSON object.")

    metadata = _extract_metadata(body)

    if body.get("resume") is not None:
        raw_messages = body.get("messages")
        discarded = len(raw_messages) if isinstance(raw_messages, list) else 0
        return ParsedTurn(
            resume=_parse_resume(body["resume"]),
            request_metadata=metadata,
            discarded_client_messages=discarded,
        )

    if "messages" in body:
        raw_messages = body["messages"]
        if not isinstance(raw_messages, list) or not raw_messages:
            raise PayloadValidationError("'messages' must be a non-empty list.")
        discarded = len(raw_messages) - 1
        content, attachments = _extract_from_message(raw_messages[-1])
        if isinstance(body.get("attachments"), list):
            attachments.extend(_parse_attachment(item) for item in body["attachments"])
        if not content and not attachments:
            raise PayloadValidationError("User message must include text content or attachments.")
        return ParsedTurn(
            content=content,
            attachments=tuple(attachments),
            request_metadata=metadata,
            discarded_client_messages=discarded,
        )

    raw_content = body.get("content")
    if raw_content is not None and not isinstance(raw_content, str):
        raise PayloadValidationError("'content' must be a string.")
    content = (raw_content or "").strip()
    raw_attachments = body.get("attachments")
    if raw_attachments is not None and not isinstance(raw_attachments, list):
        raise PayloadValidationError("'attachments' must be a list.")
    attachments = tuple(_parse_attachment(item) for item in (raw_attachments or ()))
    if not content and not attachments:
        raise PayloadValidationError(
            "Turn payload must include 'content', 'attachments', or 'resume'."
        )
    return ParsedTurn(
        content=content,
        attachments=attachments,
        request_metadata=metadata,
    )
