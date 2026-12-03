"""Bulk AI alt-text suggestion queries and atomic CAS per-tenant runner.

Runs per-tenant under ``tenant_context``, acquires an exclusive DB lease via
:mod:`pagebuilder.media.ai_bulk_store`, claims each asset via CAS before
calling the vision provider, and NEVER overwrites ``MediaAsset.alt_text``.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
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
from pagebuilder.media.ai_bulk_store import (
    LEASE_HEARTBEAT_SECONDS,
    acquire_job_lease,
    claim_asset,
    finish_job,
    record_item,
    renew_job_lease,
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
    """Generate alt-text suggestions for one tenant's images with empty ``alt_text``."""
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
    lease_owner = uuid.uuid4().hex

    with tenant_context(tenant_id):
        async with session_factory() as db:
            assets = await list_missing_alt_text(
                db, folder=folder, unfiled_only=unfiled_only, limit=limit
            )

        acquired, existing_summary = await acquire_job_lease(
            session_factory,
            run_id=run_id,
            tenant_id=tenant_id,
            locale=locale,
            folder=folder,
            total=len(assets),
            lease_owner=lease_owner,
        )
        if not acquired:
            return existing_summary or {
                "locale": locale,
                "total": len(assets),
                "processed": 0,
                "suggestions": [],
                "error": None,
            }

        async def _heartbeat() -> None:
            while True:
                await asyncio.sleep(LEASE_HEARTBEAT_SECONDS)
                try:
                    alive = await renew_job_lease(
                        session_factory,
                        run_id=run_id,
                        tenant_id=tenant_id,
                        lease_owner=lease_owner,
                    )
                    if not alive:
                        return
                except Exception:
                    return

        top_error: str | None = None
        heartbeat_task = asyncio.create_task(_heartbeat())
        try:
            for asset in assets:
                asset_id = asset.id or 0
                if not await claim_asset(
                    session_factory,
                    run_id=run_id,
                    tenant_id=tenant_id,
                    lease_owner=lease_owner,
                    asset_id=asset_id,
                ):
                    continue

                item = BulkAltTextItem(
                    asset_id=asset_id,
                    original_filename=asset.original_filename,
                    url=media_url(media_url_prefix, asset.filename, asset.tenant_id),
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
                    prog = await record_item(
                        session_factory,
                        run_id=run_id,
                        tenant_id=tenant_id,
                        lease_owner=lease_owner,
                        item=item,
                    )
                    if prog is not None and on_progress is not None:
                        on_progress(*prog)
                    if exc.code in _STOP_CODES:
                        top_error = exc.code
                        break
                    continue
                except (FileNotFoundError, UnsupportedMediaError):
                    item.error = "missing_file"

                prog = await record_item(
                    session_factory,
                    run_id=run_id,
                    tenant_id=tenant_id,
                    lease_owner=lease_owner,
                    item=item,
                )
                if prog is not None and on_progress is not None:
                    on_progress(*prog)
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task

        return await finish_job(
            session_factory,
            run_id=run_id,
            tenant_id=tenant_id,
            lease_owner=lease_owner,
            top_error=top_error,
        )
