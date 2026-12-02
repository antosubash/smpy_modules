"""Pydantic AI message serialization with binary image stripping.

Raw binary image bytes (``BinaryContent`` / ``BinaryImage`` or ``data:image/...``
URLs) are never persisted in ``ai_messages.payload_json``: they are replaced
with lightweight metadata descriptors ``{kind: "image_omitted", media_type,
sha256, size_bytes, ref}``. On deserialization, those descriptors become a brief
text placeholder so Pydantic AI accepts follow-up turns cleanly without
re-sending stale multi-MiB image payloads.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping, Sequence
from typing import Any, Final

from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter

IMAGE_OMITTED_KIND: Final = "image_omitted"
_DATA_IMAGE_PREFIX: Final = "data:image/"
_BASE64_MARKER: Final = ";base64,"


def _omitted_descriptor(
    raw_bytes: bytes,
    *,
    media_type: str,
    ref: str | None,
) -> dict[str, Any]:
    return {
        "kind": IMAGE_OMITTED_KIND,
        "media_type": media_type,
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "size_bytes": len(raw_bytes),
        "ref": ref,
    }


def _decode_b64(encoded: str) -> bytes:
    try:
        return base64.b64decode(encoded, validate=False)
    except Exception:
        return encoded.encode("utf-8")


def _strip_binary(value: Any) -> Any:
    if isinstance(value, list):
        return [_strip_binary(item) for item in value]
    if not isinstance(value, Mapping):
        return value

    kind = value.get("kind")
    if kind == "binary" and isinstance(value.get("data"), str):
        raw = _decode_b64(value["data"])
        media_type = str(value.get("media_type") or "application/octet-stream")
        ref = value.get("identifier")
        return _omitted_descriptor(
            raw,
            media_type=media_type,
            ref=str(ref) if ref is not None else None,
        )

    if kind == "image-url" and isinstance(value.get("url"), str):
        url: str = value["url"]
        if url.startswith(_DATA_IMAGE_PREFIX) and _BASE64_MARKER in url:
            header, b64_part = url.split(_BASE64_MARKER, 1)
            media_type = header.removeprefix("data:") or str(
                value.get("media_type") or "image/png"
            )
            raw = _decode_b64(b64_part)
            ref = value.get("identifier")
            return _omitted_descriptor(
                raw,
                media_type=media_type,
                ref=str(ref) if ref is not None else None,
            )

    return {k: _strip_binary(v) for k, v in value.items()}


def _omitted_note(descriptor: Mapping[str, Any]) -> str:
    media_type = descriptor.get("media_type") or "image"
    ref = descriptor.get("ref")
    if ref:
        return f"[image omitted: {media_type}, ref={ref}]"
    return f"[image omitted: {media_type}]"


def _restore_omitted(value: Any) -> Any:
    if isinstance(value, list):
        return [_restore_omitted(item) for item in value]
    if not isinstance(value, Mapping):
        return value
    if value.get("kind") == IMAGE_OMITTED_KIND:
        return _omitted_note(value)
    return {k: _restore_omitted(v) for k, v in value.items()}


def serialize_messages(messages: Sequence[ModelMessage]) -> list[dict[str, Any]]:
    """Serialize Pydantic AI messages to JSON-safe dicts with binary images stripped."""
    if not messages:
        return []
    dumped = ModelMessagesTypeAdapter.dump_python(list(messages), mode="json")
    return [_strip_binary(item) for item in dumped]


def deserialize_messages(payloads: Sequence[Mapping[str, Any]]) -> list[ModelMessage]:
    """Restore persisted message dicts into valid Pydantic AI ``ModelMessage`` instances."""
    if not payloads:
        return []
    restored = [_restore_omitted(item) for item in payloads]
    return list(ModelMessagesTypeAdapter.validate_python(restored))
