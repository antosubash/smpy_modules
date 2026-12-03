"""Images' privacy and once-per-lease gates around one shared AI call.

The display copy alone may leave; ``_start_once`` claims the provider call
before preparation or metering. A redelivery loses that claim and stops.
``sm_ai.contracts.call`` owns charging and provider execution, with no SDK
or output-validation retries. The consumer owns image preparation, prompts,
output types and conversion to the pipeline's failure/result shapes.
"""

from __future__ import annotations

import asyncio
import io
from typing import Any

from pydantic import BaseModel

from sm_images.pipeline.step import StepContext, StepOutcome, failure

__all__ = ["ai_call", "metering_key", "prepare_image", "run_structured"]

JPEG_QUALITY = 85


def prepare_image(data: bytes, max_side: int) -> bytes:
    """A JPEG no larger than ``max_side`` on either side, with no metadata."""
    from PIL import Image, ImageOps

    from sm_images.ingest.guards import guard_pixels
    from sm_images.pipeline.processing.heif import register_heif

    register_heif()
    guard_pixels(data)  # the decompression-bomb guard, before any decode
    with Image.open(io.BytesIO(data)) as src:
        src.load()
        img = ImageOps.exif_transpose(src).convert("RGB")
    img.thumbnail((max_side, max_side))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=JPEG_QUALITY)  # no exif= : nothing carried over
    return out.getvalue()


async def run_structured(
    instruction: str,
    output_type: type[BaseModel] | type[str],
    images: list[bytes],
    *,
    model: Any = None,
    tier: Any = "chat",
    temperature: float | None = None,
    tenant_id: str,
    idempotency_key: str,
    source: str,
    session_factory: Any = None,
) -> tuple[Any, str]:
    """``(data, model_name)``: a dict (by alias) for a model output type, else text.
    ``temperature`` is sent when given (a group consolidation asks for 0)."""
    from pydantic_ai import BinaryContent
    from sm_ai import contracts

    call_kwargs: dict[str, Any] = {
        "images": [BinaryContent(data=img, media_type="image/jpeg") for img in images],
        "model": model,
        "temperature": temperature,
        "tenant_id": tenant_id,
        "idempotency_key": idempotency_key,
        "source": source,
        "session_factory": session_factory,
    }
    if tier != "chat":
        call_kwargs["tier"] = tier
    result = await contracts.call(instruction, output_type, **call_kwargs)
    out = result.output
    if isinstance(out, BaseModel):
        out = out.model_dump(mode="json", by_alias=True, exclude_unset=True)
    return out, result.model_name


def metering_key(ctx: StepContext, version: int, token: Any) -> str:
    """``images:prompt:<digest>`` (``images:step:`` for a built-in AI step) of
    tenant, image, step, version and lease token: see
    :mod:`sm_images.core.billing.metering_keys`."""
    from sm_images.core.billing.metering_keys import digest_key

    kind = "images:prompt" if ctx.step.id.startswith("prompt:") else "images:step"
    return digest_key(kind, ctx.tenant_id, ctx.image.id, ctx.step.id, version, token)


async def _start_once(ctx: StepContext, staging: Any) -> None:
    """Claim the provider call for this lease; ``LostLease`` for a duplicate."""
    from datetime import UTC, datetime

    from simple_module_db import finalize_session

    from sm_images.pipeline.claim import LostLease
    from sm_images.pipeline.cycle import start_external_call

    async with staging.session_factory() as db:
        won = await start_external_call(
            db, ctx.tenant_id, ctx.image.id, ctx.step.id, staging.token, datetime.now(UTC)
        )
        await finalize_session(db)
    if not won:
        raise LostLease(f"{ctx.step.id} on {ctx.image.id}: the provider call already started")


async def ai_call(
    ctx: StepContext,
    instruction: str,
    output_type: type[BaseModel] | type[str],
    *,
    version: int,
    max_side: int,
    source: str,
    tier: Any = "chat",
) -> tuple[Any, str] | StepOutcome:
    """Gate, meter and run one call for ``ctx``'s image; a failed outcome or
    ``(data, model_name)``."""
    from sm_ai import contracts

    staging = getattr(ctx, "_staging", None)
    if staging is None:
        raise RuntimeError(f"step {ctx.step.id!r} runs only under the pipeline executor")
    if not staging.display_safe:  # the executor refuses first; kept as a second guard
        return failure("display_not_ready", "the display copy is not redacted yet")
    try:
        model = (
            contracts.resolve_model(tier=tier, max_retries=0)
            if tier != "chat"
            else contracts.resolve_model(max_retries=0)
        )  # no SDK retries: one charge, one request
    except contracts.AiError as exc:
        return failure("ai_not_configured", exc)
    await _start_once(ctx, staging)
    picture = await asyncio.to_thread(prepare_image, await ctx.read_display(), max_side)
    try:
        return await run_structured(
            instruction,
            output_type,
            [picture],
            model=model,
            tier=tier,
            tenant_id=staging.subject or ctx.tenant_id,
            idempotency_key=metering_key(ctx, version, staging.token),
            source=source,
            session_factory=staging.session_factory,
        )
    except contracts.AiCallError as exc:
        return failure(exc.code, exc)
