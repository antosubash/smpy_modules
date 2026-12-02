"""Tests for multimodal attachment validation and consumer reference resolution."""

from __future__ import annotations

import base64

import pytest
from pydantic_ai import BinaryContent
from sm_ai.agents.attachments import AttachmentValidationError, resolve_attachments
from sm_ai.agents.types import AiRequestContext, AttachmentInput


def _ctx() -> AiRequestContext:
    return AiRequestContext(tenant_id="t1", user_id="u1")


@pytest.mark.anyio
async def test_inline_image_valid_and_data_url() -> None:
    raw = b"\x89PNG\r\n\x1a\nfake-png"
    b64 = base64.b64encode(raw).decode("ascii")

    items = [
        AttachmentInput(kind="inline", media_type="image/png", data_base64=b64),
        AttachmentInput(
            kind="inline",
            media_type="",
            data_base64=f"data:image/webp;base64,{b64}",
        ),
    ]
    resolved = await resolve_attachments(items, context=_ctx())
    assert len(resolved) == 2
    assert resolved[0] == BinaryContent(data=raw, media_type="image/png")
    assert resolved[1] == BinaryContent(data=raw, media_type="image/webp")


@pytest.mark.anyio
async def test_inline_image_rejects_disallowed_mime_size_count_and_bad_b64() -> None:
    b64 = base64.b64encode(b"123456").decode("ascii")

    with pytest.raises(AttachmentValidationError, match="Unsupported image MIME"):
        await resolve_attachments(
            [AttachmentInput(kind="inline", media_type="image/svg+xml", data_base64=b64)],
            context=_ctx(),
        )

    with pytest.raises(AttachmentValidationError, match="invalid base64"):
        await resolve_attachments(
            [AttachmentInput(kind="inline", media_type="image/png", data_base64="!!!not-b64")],
            context=_ctx(),
        )

    with pytest.raises(AttachmentValidationError, match="exceeds maximum size"):
        await resolve_attachments(
            [AttachmentInput(kind="inline", media_type="image/jpeg", data_base64=b64)],
            context=_ctx(),
            max_bytes=4,
        )

    with pytest.raises(AttachmentValidationError, match="Too many attachments"):
        await resolve_attachments(
            [AttachmentInput(kind="inline", media_type="image/png", data_base64=b64)] * 3,
            context=_ctx(),
            max_count=2,
        )


@pytest.mark.anyio
async def test_ref_attachment_uses_resolver_and_enforces_checks() -> None:
    seen: list[tuple[str, str]] = []

    async def resolver(ctx: AiRequestContext, ref: str) -> BinaryContent:
        seen.append((ctx.user_id, ref))
        return BinaryContent(data=b"jpeg-bytes", media_type="image/jpeg")

    resolved = await resolve_attachments(
        [AttachmentInput(kind="ref", ref="tile:42")],
        context=_ctx(),
        resolver=resolver,
    )
    assert seen == [("u1", "tile:42")]
    assert resolved == [BinaryContent(data=b"jpeg-bytes", media_type="image/jpeg")]

    with pytest.raises(AttachmentValidationError, match="not enabled"):
        await resolve_attachments(
            [AttachmentInput(kind="ref", ref="tile:42")],
            context=_ctx(),
            resolver=None,
        )

    async def bad_mime_resolver(_ctx: AiRequestContext, _ref: str) -> BinaryContent:
        return BinaryContent(data=b"pdf", media_type="application/pdf")

    with pytest.raises(AttachmentValidationError, match="MIME type"):
        await resolve_attachments(
            [AttachmentInput(kind="ref", ref="doc:1")],
            context=_ctx(),
            resolver=bad_mime_resolver,
        )
