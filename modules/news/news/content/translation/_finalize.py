"""Atomic finalization and failure transitions for news article translation jobs (#393)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from news.content.translation.chunking import reassemble_entries
from news.content.translation.extract import apply_article_draft
from news.core.constants import MAX_TITLE_LEN, MAX_URL_LEN
from news.models import NOT_TRASHED, ArticleStatus, ArticleTranslationJob, NewsArticle

logger = logging.getLogger(__name__)


def _normalize_to_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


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
    res = await db.execute(
        update(ArticleTranslationJob)
        .where(
            ArticleTranslationJob.id == job_id,
            ArticleTranslationJob.tenant_id == tenant_id,
            ArticleTranslationJob.version == version,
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
    if res.rowcount == 1:
        from news.core import constants, live

        live.broadcast_translation_job_sync(
            job_id, event=constants.REALTIME_EVENT_FAILED, tenant_id=tenant_id
        )


async def finalize_job(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: int,
    state: dict[str, Any],
) -> str:
    """Atomically apply translated draft fields to ``NewsArticle`` and mark the job complete."""
    chunks: list[dict[str, Any]] = state["chunks_payload"]
    translated_map: dict[str, list[str]] = state["translated_chunks"]
    all_paths, all_translations = reassemble_entries(chunks, translated_map)
    applied = apply_article_draft(state["base_snapshot"], all_paths, all_translations)

    article_id: int = state["article_id"]
    expected = _normalize_to_utc(state["expected_updated_at"])

    try:
        lock_res = await db.execute(
            update(NewsArticle)
            .where(NewsArticle.id == article_id, NewsArticle.tenant_id == tenant_id, NOT_TRASHED)
            .values(updated_at=NewsArticle.updated_at)
            .execution_options(synchronize_session=False)
        )
        if lock_res.rowcount != 1:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code="article_not_found",
            )
            return "failed"

        article = await db.get(NewsArticle, article_id, populate_existing=True)
        if article is None or article.deleted_at is not None:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code="article_not_found",
            )
            return "failed"

        if article.status != ArticleStatus.DRAFT:
            await db.rollback()
            await fail_job(
                db,
                tenant_id=tenant_id,
                job_id=job_id,
                version=state["version"],
                code=(
                    "published_target"
                    if article.status == ArticleStatus.PUBLISHED
                    else "non_draft_target"
                ),
            )
            return "failed"

        # Preserve explicit None: untouched rows must still have updated_at IS NULL.
        if _normalize_to_utc(article.updated_at) != expected:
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
            values["title"] = _clamp(applied["title"], MAX_TITLE_LEN)
        if "meta_description" in applied:
            values["meta_description"] = _clamp(applied["meta_description"], MAX_URL_LEN)
        if "draft_data" in applied and isinstance(applied["draft_data"], dict):
            values["draft_data"] = applied["draft_data"]

        updated_guard = (
            NewsArticle.updated_at.is_(None)
            if article.updated_at is None
            else NewsArticle.updated_at == article.updated_at
        )
        write_res = await db.execute(
            update(NewsArticle)
            .where(
                NewsArticle.id == article_id,
                NewsArticle.tenant_id == tenant_id,
                NOT_TRASHED,
                NewsArticle.status == ArticleStatus.DRAFT,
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
            update(ArticleTranslationJob)
            .where(
                ArticleTranslationJob.id == job_id,
                ArticleTranslationJob.tenant_id == tenant_id,
                ArticleTranslationJob.version == state["version"],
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
        from news.core import constants, live

        live.broadcast_translation_job_sync(
            job_id, event=constants.REALTIME_EVENT_COMPLETED, tenant_id=tenant_id
        )
        return "done"
    except Exception as exc:
        logger.warning(
            "news translation job %s finalization failed (%s)",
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
