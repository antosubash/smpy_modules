"""Atomic finalization and failure transitions for pagebuilder translation jobs (#393)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from pagebuilder.content.service._common import _normalize_to_utc
from pagebuilder.content.translation.chunking import reassemble_entries
from pagebuilder.content.translation.extract import apply_page_draft
from pagebuilder.models import NOT_TRASHED, Page, PageStatus, PageTranslationJob

logger = logging.getLogger(__name__)

_MAX_TITLE = 300
_MAX_META_TITLE = 200
_MAX_META_DESCRIPTION = 500


def _clamp(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit]
    return value


async def fail_job(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: int,
    version: int,
    code: str,
    detail: str | None = None,
) -> None:
    """Transition ``job_id`` to terminal ``failed`` under CAS."""
    await db.execute(
        update(PageTranslationJob)
        .where(
            PageTranslationJob.id == job_id,
            PageTranslationJob.tenant_id == tenant_id,
            PageTranslationJob.version == version,
        )
        .values(
            status="failed",
            error_code=code,
            error_detail=(detail or code)[:500],
            lease_expires_at=None,
            version=version + 1,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def finalize_job(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: int,
    state: dict[str, Any],
) -> str:
    """Atomically apply translated draft fields to ``Page`` and mark the job complete."""
    chunks: list[dict[str, Any]] = state["chunks_payload"]
    translated_map: dict[str, list[str]] = state["translated_chunks"]
    all_paths, all_translations = reassemble_entries(chunks, translated_map)
    applied = apply_page_draft(state["base_snapshot"], all_paths, all_translations)

    page_id: int = state["page_id"]
    expected = _normalize_to_utc(state["expected_updated_at"])

    try:
        # Row lock works on both SQLite and Postgres (mirrors `_fresh.py`).
        lock_res = await db.execute(
            update(Page)
            .where(Page.id == page_id, Page.tenant_id == tenant_id, NOT_TRASHED)
            .values(updated_at=Page.updated_at)
            .execution_options(synchronize_session=False)
        )
        if lock_res.rowcount != 1:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code="page_not_found",
            )
            return "failed"

        page = await db.get(Page, page_id, populate_existing=True)
        if page is None or page.deleted_at is not None:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code="page_not_found",
            )
            return "failed"

        if page.status != PageStatus.DRAFT:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code=(
                    "published_target"
                    if page.status == PageStatus.PUBLISHED
                    else "non_draft_target"
                ),
            )
            return "failed"

        # Preserve explicit None: untouched rows must still have updated_at IS NULL.
        if _normalize_to_utc(page.updated_at) != expected:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code="conflict",
            )
            return "failed"

        values: dict[str, Any] = {"updated_at": datetime.now(UTC)}
        if "title" in applied and isinstance(applied["title"], str):
            values["title"] = _clamp(applied["title"], _MAX_TITLE)
        if "meta_title" in applied:
            values["meta_title"] = _clamp(applied["meta_title"], _MAX_META_TITLE)
        if "meta_description" in applied:
            values["meta_description"] = _clamp(
                applied["meta_description"], _MAX_META_DESCRIPTION
            )
        if "draft_data" in applied and isinstance(applied["draft_data"], dict):
            values["draft_data"] = applied["draft_data"]

        updated_guard = (
            Page.updated_at.is_(None)
            if page.updated_at is None
            else Page.updated_at == page.updated_at
        )
        write_res = await db.execute(
            update(Page)
            .where(
                Page.id == page_id,
                Page.tenant_id == tenant_id,
                NOT_TRASHED,
                Page.status == PageStatus.DRAFT,
                updated_guard,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if write_res.rowcount != 1:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code="conflict",
            )
            return "failed"

        job_res = await db.execute(
            update(PageTranslationJob)
            .where(
                PageTranslationJob.id == job_id,
                PageTranslationJob.tenant_id == tenant_id,
                PageTranslationJob.version == state["version"],
            )
            .values(
                status="completed",
                completed_chunks=len(chunks),
                lease_expires_at=None,
                version=state["version"] + 1,
            )
            .execution_options(synchronize_session=False)
        )
        if job_res.rowcount != 1:
            await db.rollback()
            return "busy"
        await db.commit()
        return "done"
    except Exception as exc:
        logger.warning(
            "pagebuilder translation job %s finalization failed (%s)",
            job_id,
            type(exc).__name__,
        )
        await db.rollback()
        await fail_job(
            db,
            tenant_id=tenant_id,
            job_id=job_id,
            version=state["version"],
            code="finalize_error",
        )
        return "failed"
