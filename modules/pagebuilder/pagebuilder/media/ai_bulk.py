"""Bulk AI alt-text suggestion queries and per-tenant runner.

Runs per-tenant under ``tenant_context`` and NEVER overwrites
``MediaAsset.alt_text`` directly: each run returns reviewable per-asset
suggestions that the editor accepts or edits before saving.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from simple_module_db import is_valid_tenant_id, tenant_context
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from pagebuilder.contracts.schemas import BulkAltTextItem
from pagebuilder.media.ai_alt_text import (
    AI_NOT_CONFIGURED,
    RASTER_IMAGE_TYPES,
    UnsupportedMediaError,
    is_ai_installed,
    suggest_for_asset_worker,
)
from pagebuilder.media.media_files import media_url
from pagebuilder.models import MediaAsset

_STOP_CODES = frozenset({"quota_exceeded", AI_NOT_CONFIGURED})


def _missing_alt_stmt(*, folder: str | None = None, unfiled_only: bool = False):
    stmt = (
        select(MediaAsset)
        .where(col(MediaAsset.content_type).in_(RASTER_IMAGE_TYPES))
        .where(func.trim(col(MediaAsset.alt_text)) == "")
    )
    if unfiled_only:
        stmt = stmt.where(col(MediaAsset.folder).is_(None))
    elif folder is not None:
        stmt = stmt.where(col(MediaAsset.folder) == folder)
    return stmt


async def count_missing_alt_text(
    db: AsyncSession,
    *,
    folder: str | None = None,
    unfiled_only: bool = False,
) -> int:
    """Count raster image assets with empty ``alt_text`` in the bound tenant."""
    inner = _missing_alt_stmt(folder=folder, unfiled_only=unfiled_only).subquery()
    result = await db.execute(select(func.count()).select_from(inner))
    return int(result.scalar_one())


async def list_missing_alt_text(
    db: AsyncSession,
    *,
    folder: str | None = None,
    unfiled_only: bool = False,
    limit: int = 50,
) -> list[MediaAsset]:
    """Return up to *limit* newest raster image assets with empty ``alt_text``."""
    stmt = (
        _missing_alt_stmt(folder=folder, unfiled_only=unfiled_only)
        .order_by(col(MediaAsset.id).desc())
        .limit(max(1, min(limit, 100)))
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def run_bulk_suggest_alt_text_async(
    session_factory: Any,
    *,
    tenant_id: str,
    locale: str,
    run_id: str,
    media_root: Path,
    media_url_prefix: str = "/media",
    folder: str | None = None,
    unfiled_only: bool = False,
    limit: int = 50,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Generate alt-text suggestions for one tenant's images with empty ``alt_text``.

    Runs strictly inside ``tenant_context(tenant_id)`` and never writes to
    ``MediaAsset.alt_text``. Returns a JSON-serializable summary dict suitable
    for ``TaskExecution.result``.
    """
    if not is_valid_tenant_id(tenant_id):
        raise ValueError(f"Invalid tenant_id for bulk alt-text task: {tenant_id!r}")
    if not is_ai_installed():
        return {
            "locale": locale,
            "total": 0,
            "processed": 0,
            "suggestions": [],
            "error": AI_NOT_CONFIGURED,
        }

    from sm_ai.contracts import AiCallError

    with tenant_context(tenant_id):
        async with session_factory() as db:
            assets = await list_missing_alt_text(
                db, folder=folder, unfiled_only=unfiled_only, limit=limit
            )

        total = len(assets)
        suggestions: list[dict[str, Any]] = []
        processed = 0
        top_error: str | None = None

        for asset in assets:
            asset_id = asset.id or 0
            asset_url = media_url(media_url_prefix, asset.filename, asset.tenant_id)
            item = BulkAltTextItem(
                asset_id=asset_id,
                original_filename=asset.original_filename,
                url=asset_url,
            )
            try:
                suggested, model_name = await suggest_for_asset_worker(
                    asset,
                    media_root=media_root,
                    locale=locale,
                    tenant_id=tenant_id,
                    idempotency_key=f"pb:media-alt:{run_id}:{asset_id}",
                    session_factory=session_factory,
                )
                item.suggested_alt_text = suggested
                item.model_name = model_name
            except AiCallError as exc:
                item.error = exc.code
                suggestions.append(item.model_dump())
                processed += 1
                if on_progress is not None:
                    on_progress(processed, total)
                if exc.code in _STOP_CODES:
                    top_error = exc.code
                    break
                continue
            except (FileNotFoundError, UnsupportedMediaError):
                item.error = "missing_file"
            suggestions.append(item.model_dump())
            processed += 1
            if on_progress is not None:
                on_progress(processed, total)

    return {
        "locale": locale,
        "total": total,
        "processed": processed,
        "suggestions": suggestions,
        "error": top_error,
    }
