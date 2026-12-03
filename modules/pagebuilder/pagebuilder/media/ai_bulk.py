"""Bulk AI alt-text suggestion queries and replay-safe per-tenant runner.

Runs per-tenant under ``tenant_context``, records per-asset execution claims in
``MediaAltTextJob`` before calling the vision provider (so redelivered tasks
never repeat provider calls), and NEVER overwrites ``MediaAsset.alt_text``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from simple_module_db import current_tenant_id, is_valid_tenant_id, tenant_context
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
from pagebuilder.models import MediaAltTextJob, MediaAsset

_STOP_CODES = frozenset({"quota_exceeded", AI_NOT_CONFIGURED})
_TERMINAL_STATUSES = frozenset({"succeeded", "failed"})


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


def _job_summary(job: MediaAltTextJob) -> dict[str, Any]:
    return {
        "locale": job.locale,
        "total": job.total,
        "processed": job.processed,
        "suggestions": list(job.suggestions or []),
        "error": job.error,
    }


async def _ensure_running_job(
    session_factory: Any,
    *,
    run_id: str,
    locale: str,
    folder: str | None,
    total: int,
) -> dict[str, Any] | None:
    """Create or transition *run_id* to ``running``; returns summary if already terminal."""
    async with session_factory() as db:
        job = await db.get(MediaAltTextJob, run_id)
        if job is None:
            job = MediaAltTextJob(
                id=run_id,
                status="running",
                locale=locale,
                folder=folder,
                total=total,
                processed=0,
                suggestions=[],
                claimed_asset_ids=[],
            )
            db.add(job)
            await db.commit()
            return None
        if job.status in _TERMINAL_STATUSES:
            return _job_summary(job)
        job.status = "running"
        job.total = max(job.total, total)
        db.add(job)
        await db.commit()
        return None


async def _claim_asset(session_factory: Any, *, run_id: str, asset_id: int) -> bool:
    """Persist a claim for *asset_id* before calling the vision provider.

    Returns ``False`` when *asset_id* was already claimed by an earlier attempt
    of *run_id* (preventing duplicate provider calls on task redelivery).
    """
    async with session_factory() as db:
        stmt = select(MediaAltTextJob).where(col(MediaAltTextJob.id) == run_id).with_for_update()
        job = (await db.execute(stmt)).scalar_one_or_none()
        if job is None or job.status in _TERMINAL_STATUSES:
            return False
        claimed = list(job.claimed_asset_ids or [])
        if asset_id in claimed:
            return False
        claimed.append(asset_id)
        job.claimed_asset_ids = claimed
        db.add(job)
        await db.commit()
        return True


async def _record_item(
    session_factory: Any, *, run_id: str, item: BulkAltTextItem
) -> tuple[int, int]:
    async with session_factory() as db:
        stmt = select(MediaAltTextJob).where(col(MediaAltTextJob.id) == run_id).with_for_update()
        job = (await db.execute(stmt)).scalar_one()
        suggestions = list(job.suggestions or [])
        suggestions.append(item.model_dump())
        job.suggestions = suggestions
        job.processed = len(suggestions)
        db.add(job)
        await db.commit()
        return job.processed, job.total


async def _finish_job(
    session_factory: Any, *, run_id: str, top_error: str | None
) -> dict[str, Any]:
    async with session_factory() as db:
        stmt = select(MediaAltTextJob).where(col(MediaAltTextJob.id) == run_id).with_for_update()
        job = (await db.execute(stmt)).scalar_one()
        suggestions = list(job.suggestions or [])
        has_any_success = any(bool(s.get("suggested_alt_text")) for s in suggestions)
        job.error = top_error
        job.status = "failed" if (top_error and not has_any_success) else "succeeded"
        db.add(job)
        await db.commit()
        return _job_summary(job)


async def run_bulk_suggest_alt_text_async(
    session_factory: Any,
    *,
    tenant_id: str,
    billing_subject: str | None = None,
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

    Refuses if a different tenant is already bound, binds ``tenant_context(tenant_id)``
    for all DB reads/writes, meters against *billing_subject* (supporting per-user
    ``user:<uuid>`` subjects), claims each asset before calling the provider, and
    never writes to ``MediaAsset.alt_text``.
    """
    if not is_valid_tenant_id(tenant_id):
        raise ValueError(f"Invalid tenant_id for bulk alt-text task: {tenant_id!r}")
    bound = current_tenant_id.get()
    if bound is not None and bound != tenant_id:
        raise RuntimeError(
            f"Bulk alt-text task for tenant {tenant_id!r} refused while {bound!r} is bound"
        )
    if not is_ai_installed():
        return {
            "locale": locale,
            "total": 0,
            "processed": 0,
            "suggestions": [],
            "error": AI_NOT_CONFIGURED,
        }

    from sm_ai.contracts import AiCallError

    eff_subject = billing_subject or tenant_id

    with tenant_context(tenant_id):
        async with session_factory() as db:
            assets = await list_missing_alt_text(
                db, folder=folder, unfiled_only=unfiled_only, limit=limit
            )

        terminal = await _ensure_running_job(
            session_factory,
            run_id=run_id,
            locale=locale,
            folder=folder,
            total=len(assets),
        )
        if terminal is not None:
            return terminal

        top_error: str | None = None
        for asset in assets:
            asset_id = asset.id or 0
            if not await _claim_asset(session_factory, run_id=run_id, asset_id=asset_id):
                continue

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
                    billing_subject=eff_subject,
                    idempotency_key=f"pb:media-alt:{run_id}:{asset_id}",
                    session_factory=session_factory,
                )
                item.suggested_alt_text = suggested
                item.model_name = model_name
            except AiCallError as exc:
                item.error = exc.code
                processed, total = await _record_item(session_factory, run_id=run_id, item=item)
                if on_progress is not None:
                    on_progress(processed, total)
                if exc.code in _STOP_CODES:
                    top_error = exc.code
                    break
                continue
            except (FileNotFoundError, UnsupportedMediaError):
                item.error = "missing_file"

            processed, total = await _record_item(session_factory, run_id=run_id, item=item)
            if on_progress is not None:
                on_progress(processed, total)

        return await _finish_job(session_factory, run_id=run_id, top_error=top_error)
