"""Multimodal attachment validation and server-side reference resolution."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Sequence
from typing import Final

from pydantic_ai import BinaryContent

from sm_ai.agents.types import AiRequestContext, AttachmentInput, AttachmentResolver
from sm_ai.core.constants import (
    DEFAULT_MAX_ATTACHMENT_BYTES,
    DEFAULT_MAX_ATTACHMENTS_PER_TURN,
)

ALLOWED_IMAGE_MIME_TYPES: Final[frozenset[str]] = frozenset(
    {"image/png", "image/jpeg", "image/webp"}
)


class AttachmentValidationError(ValueError):
    """Raised when an attachment fails MIME, size, count, or resolver checks."""


def _strip_data_url_prefix(raw: str, media_type: str) -> tuple[str, str]:
    """Strip an optional ``data:<mime>;base64,`` prefix, returning (b64, mime)."""
    text = raw.strip()
    if text.startswith("data:"):
        header, sep, payload = text.partition(",")
        if not sep or ";base64" not in header.lower():
            raise AttachmentValidationError("Inline image data URL must be base64-encoded.")
        extracted_mime = header[5:].split(";", 1)[0].strip().lower()
        return payload.strip(), (media_type or extracted_mime)
    return text, media_type


def _decode_inline(item: AttachmentInput, *, max_bytes: int) -> BinaryContent:
    raw_b64, raw_mime = _strip_data_url_prefix(item.data_base64, item.media_type.strip().lower())
    mime = raw_mime.strip().lower()
    if mime not in ALLOWED_IMAGE_MIME_TYPES:
        allowed = ", ".join(sorted(ALLOWED_IMAGE_MIME_TYPES))
        raise AttachmentValidationError(
            f"Unsupported image MIME type {mime!r}; allowed: {allowed}."
        )
    if not raw_b64:
        raise AttachmentValidationError("Inline image attachment has empty data.")
    # Guard memory before decoding huge strings.
    max_b64_len = ((max_bytes + 2) // 3) * 4 + 4
    if len(raw_b64) > max_b64_len:
        raise AttachmentValidationError(
            f"Inline image exceeds maximum size of {max_bytes} bytes."
        )
    try:
        data = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AttachmentValidationError("Inline image contains invalid base64 data.") from exc
    if not data:
        raise AttachmentValidationError("Inline image attachment decoded to empty bytes.")
    if len(data) > max_bytes:
        raise AttachmentValidationError(
            f"Inline image exceeds maximum size of {max_bytes} bytes."
        )
    return BinaryContent(data=data, media_type=mime)


async def _resolve_ref(
    item: AttachmentInput,
    *,
    context: AiRequestContext,
    resolver: AttachmentResolver | None,
    max_bytes: int,
) -> BinaryContent:
    ref = item.ref.strip()
    if not ref:
        raise AttachmentValidationError("Reference attachment must include a non-empty ref.")
    if resolver is None:
        raise AttachmentValidationError(
            "File reference attachments are not enabled for this agent."
        )
    resolved = await resolver(context, ref)
    if not isinstance(resolved, BinaryContent):
        raise AttachmentValidationError("Attachment resolver must return BinaryContent.")
    mime = resolved.media_type.strip().lower()
    if mime not in ALLOWED_IMAGE_MIME_TYPES:
        allowed = ", ".join(sorted(ALLOWED_IMAGE_MIME_TYPES))
        raise AttachmentValidationError(
            f"Resolved attachment MIME type {mime!r} is not allowed ({allowed})."
        )
    if not resolved.data:
        raise AttachmentValidationError("Resolved attachment is empty.")
    if len(resolved.data) > max_bytes:
        raise AttachmentValidationError(
            f"Resolved attachment exceeds maximum size of {max_bytes} bytes."
        )
    return resolved


async def resolve_attachments(
    inputs: Sequence[AttachmentInput],
    *,
    context: AiRequestContext,
    resolver: AttachmentResolver | None = None,
    max_bytes: int = DEFAULT_MAX_ATTACHMENT_BYTES,
    max_count: int = DEFAULT_MAX_ATTACHMENTS_PER_TURN,
) -> list[BinaryContent]:
    """Validate and resolve inline base64 images and consumer file references."""
    if len(inputs) > max_count:
        raise AttachmentValidationError(
            f"Too many attachments ({len(inputs)}); maximum is {max_count} per turn."
        )
    resolved: list[BinaryContent] = []
    for item in inputs:
        if item.kind == "inline":
            resolved.append(_decode_inline(item, max_bytes=max_bytes))
        elif item.kind == "ref":
            resolved.append(
                await _resolve_ref(
                    item, context=context, resolver=resolver, max_bytes=max_bytes
                )
            )
        else:
            raise AttachmentValidationError(f"Unsupported attachment kind: {item.kind!r}.")
    return resolved
