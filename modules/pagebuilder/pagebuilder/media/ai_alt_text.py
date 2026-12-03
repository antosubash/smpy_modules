"""AI alt-text suggestion for media assets via ``simple_module_ai``.

``simple_module_ai`` is an optional extra: nothing here imports it at module
scope, so pagebuilder installs and serves normally without it. Every model call
goes through ``sm_ai.contracts.call`` with ``tier="vision"`` and sends a
metadata-free thumbnail derivative (never raw original bytes). Neither the
single-asset helper nor the bulk runner mutates ``MediaAsset.alt_text``; the
editor reviews, edits and explicitly saves every suggestion.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Sequence
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, status
from PIL import Image, ImageOps, UnidentifiedImageError

from pagebuilder.core import locales
from pagebuilder.media.media_files import tenant_media_dir
from pagebuilder.models import MediaAsset

AI_SOURCE_SINGLE = "pagebuilder:media_alt_text"
AI_SOURCE_BULK = "pagebuilder:media_alt_text_bulk"
AI_TIER_VISION = "vision"
AI_NOT_CONFIGURED = "ai_not_configured"
ALT_TEXT_MAX_LENGTH = 500

#: Raster image MIME types accepted by vision models.
RASTER_IMAGE_TYPES: frozenset[str] = frozenset(
    {"image/jpeg", "image/png", "image/webp", "image/gif"}
)

#: Target minimum thumbnail width for legible vision inspection (e.g. ``w640``).
_PREFERRED_MIN_WIDTH = 512
#: Max edge when generating an on-the-fly derivative for assets without variants.
_FALLBACK_MAX_EDGE = 1024

_ERROR_STATUS: dict[str, int] = {
    "ai_not_configured": status.HTTP_503_SERVICE_UNAVAILABLE,
    "quota_exceeded": status.HTTP_402_PAYMENT_REQUIRED,
    "invalid_output": status.HTTP_502_BAD_GATEWAY,
    "ai_error": status.HTTP_502_BAD_GATEWAY,
}


class UnsupportedMediaError(ValueError):
    """Raised when an asset is not a decodable raster image for vision alt text."""


def is_ai_installed() -> bool:
    """Whether ``simple_module_ai`` is installed in the current environment."""
    try:
        return find_spec("sm_ai") is not None
    except ModuleNotFoundError:
        return False


async def _unmetered_charge() -> None:
    return None


def ai_request_dependency() -> Any:
    """Return ``sm_ai.contracts.RequiresAiRequest()`` when ``sm_ai`` is installed."""
    if not is_ai_installed():
        return Depends(_unmetered_charge)
    from sm_ai.contracts import RequiresAiRequest

    return RequiresAiRequest()


def resolve_request_billing_subject(request: Any, *, fallback: str) -> str:
    """Resolve the canonical billing subject for a request scheduling background AI work.

    In per-user billing mode this returns ``user:<uuid>`` so bulk jobs charge
    the initiating user's allowance instead of the data tenant.
    """
    if not is_ai_installed():
        return fallback
    from sm_ai.contracts import resolve_billing_subject

    return resolve_billing_subject(request, fallback=fallback)


def resolve_target_locale(
    requested: str | None,
    *,
    page_locales: Sequence[str] = (),
) -> str:
    """Resolve the content language for an alt-text suggestion.

    Explicit *requested* locales must be configured content locales (422
    otherwise). When omitted, a single shared locale across the pages using
    the asset wins; otherwise the site's default content locale is used.
    """
    if requested is not None and requested.strip():
        resolved = locales.resolve(requested)
        if resolved is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unsupported content locale: {requested!r}",
            )
        return resolved

    distinct = {loc for loc in page_locales if locales.resolve(loc) is not None}
    if len(distinct) == 1:
        return locales.resolve(next(iter(distinct))) or locales.default()
    return locales.default()


def _pick_variant(variants: dict[str, Any], folder: Path) -> tuple[Path, str] | None:
    """Choose the best existing thumbnail variant on disk (preferring >=512px)."""
    candidates: list[tuple[int, Path, str]] = []
    for meta in (variants or {}).values():
        if not isinstance(meta, dict):
            continue
        filename = meta.get("filename")
        content_type = meta.get("content_type")
        width = meta.get("width")
        if (
            not isinstance(filename, str)
            or not filename
            or not isinstance(content_type, str)
            or content_type not in RASTER_IMAGE_TYPES
            or not isinstance(width, int)
        ):
            continue
        path = folder / filename
        if path.is_file():
            candidates.append((width, path, content_type))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    for width, path, content_type in candidates:
        if width >= _PREFERRED_MIN_WIDTH:
            return path, content_type
    _, path, content_type = candidates[-1]
    return path, content_type


def _encode_vision_derivative(source: Path) -> tuple[bytes, str]:
    """Decode *source* with Pillow and re-encode a bounded, metadata-free WebP.

    Never returns raw original bytes so embedded EXIF/GPS/comment chunks cannot
    leak to an external vision provider even for small images without variants.
    """
    try:
        with Image.open(source) as img:
            transposed = ImageOps.exif_transpose(img)
            converted = transposed.convert("RGBA" if "A" in transposed.mode else "RGB")
            converted.thumbnail((_FALLBACK_MAX_EDGE, _FALLBACK_MAX_EDGE), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            converted.save(buf, format="WEBP", quality=82, method=4)
            return buf.getvalue(), "image/webp"
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise UnsupportedMediaError(
            "Image could not be decoded for alt text suggestion"
        ) from exc


def read_vision_thumbnail(asset: MediaAsset, media_root: Path) -> tuple[bytes, str]:
    """Read metadata-free thumbnail bytes + MIME type for *asset*.

    Uses a pre-generated WebP thumbnail variant when available; otherwise
    always decodes and re-encodes a bounded, metadata-free WebP derivative.
    Refuses non-image or corrupt files with :class:`UnsupportedMediaError`.
    """
    if asset.content_type not in RASTER_IMAGE_TYPES:
        raise UnsupportedMediaError(
            f"Asset content type {asset.content_type!r} does not support alt text suggestions"
        )
    folder = tenant_media_dir(media_root, asset.tenant_id)
    picked = _pick_variant(asset.variants or {}, folder)
    if picked is not None:
        path, content_type = picked
        return path.read_bytes(), content_type

    original = folder / asset.filename
    if not original.is_file():
        raise FileNotFoundError(f"Media file not found on disk: {asset.filename}")
    return _encode_vision_derivative(original)


def build_alt_text_prompt(locale: str) -> str:
    """Instruction sent to the vision model alongside the thumbnail."""
    return (
        f"Write concise, descriptive HTML alt text for this image in language '{locale}'. "
        "Describe what is visually shown for someone who cannot see the image. "
        "Return plain text only: no surrounding quotes, no markdown, and no filler prefix "
        "like 'Image of' or 'Photo of'. Keep it under 125 characters."
    )


def clean_alt_text(raw: str) -> str:
    """Normalise model output into a single clean alt-text line within DB bounds."""
    cleaned = " ".join(raw.split()).strip().strip('"').strip("'").strip()
    return cleaned[:ALT_TEXT_MAX_LENGTH]


async def suggest_for_asset(
    asset: MediaAsset,
    *,
    media_root: Path,
    locale: str,
    request_charge: object,
) -> tuple[str, str]:
    """Suggest alt text for one asset in an HTTP request (never mutates *asset*).

    Maps ``AiCallError`` to an ``HTTPException`` and raises it so
    ``RequiresAiRequest`` refunds the charge on provider failure.
    """
    if not is_ai_installed():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AI_NOT_CONFIGURED,
        )
    try:
        data, media_type = await asyncio.to_thread(read_vision_thumbnail, asset, media_root)
    except UnsupportedMediaError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media file not found on disk",
        ) from None

    from pydantic_ai import BinaryContent
    from sm_ai.contracts import AiCallError, call

    try:
        result = await call(
            build_alt_text_prompt(locale),
            str,
            images=[BinaryContent(data=data, media_type=media_type)],
            temperature=0.2,
            tier=AI_TIER_VISION,
            source=AI_SOURCE_SINGLE,
            request_charge=request_charge,
        )
    except AiCallError as exc:
        http_status = _ERROR_STATUS.get(exc.code, status.HTTP_502_BAD_GATEWAY)
        raise HTTPException(status_code=http_status, detail=exc.code) from exc

    return clean_alt_text(result.output), result.model_name


async def suggest_for_asset_worker(
    asset: MediaAsset,
    *,
    media_root: Path,
    locale: str,
    billing_subject: str,
    idempotency_key: str,
    session_factory: Any,
) -> tuple[str, str]:
    """Suggest alt text for one asset in a background task (metered per asset).

    *billing_subject* is either the tenant id (tenant billing mode) or
    ``user:<uuid>`` (per-user billing mode); ``sm_ai.contracts.call`` keeps
    usage logging on the bound data tenant while charging *billing_subject*.
    """
    data, media_type = await asyncio.to_thread(read_vision_thumbnail, asset, media_root)

    from pydantic_ai import BinaryContent
    from sm_ai.contracts import call

    result = await call(
        build_alt_text_prompt(locale),
        str,
        images=[BinaryContent(data=data, media_type=media_type)],
        temperature=0.2,
        tier=AI_TIER_VISION,
        tenant_id=billing_subject,
        idempotency_key=idempotency_key,
        source=AI_SOURCE_BULK,
        session_factory=session_factory,
    )
    return clean_alt_text(result.output), result.model_name
