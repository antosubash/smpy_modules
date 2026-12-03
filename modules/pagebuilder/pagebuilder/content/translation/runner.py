"""Durable, replay-safe slice runner for AI page draft translation jobs (#393)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from pagebuilder.content.service._common import _normalize_to_utc
from pagebuilder.content.translation.chunking import (
    TranslationChunkOutput,
    build_translation_prompt,
)
from pagebuilder.content.translation.extract import FieldPath, apply_page_draft
from pagebuilder.core.tenancy import tenant_scope
from pagebuilder.models import Page, PageTranslationJob

logger = logging.getLogger(__name__)

LEASE_SECONDS = 120
SOURCE_NAME = "pagebuilder:translate_draft"
_TERMINAL = frozenset({"completed", "failed"})


async def _claim_slice(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: int,
    now: datetime,
) -> tuple[str, dict[str, Any] | None]:
    job = await db.get(PageTranslationJob, job_id)
    if job is None:
        return "gone", None
    if job.status in _TERMINAL:
        return "done", None
    lease = _normalize_to_utc(job.lease_expires_at)
    if job.status == "running" and lease is not None and lease > now:
        return "busy", None

    claimed_version = job.version + 1
    lease_until = now + timedelta(seconds=LEASE_SECONDS)
    res = await db.execute(
        update(PageTranslationJob)
        .where(
            PageTranslationJob.id == job_id,
            PageTranslationJob.tenant_id == tenant_id,
            PageTranslationJob.version == job.version,
            PageTranslationJob.status.in_(["pending", "running"]),
        )
        .values(
            status="running",
            version=claimed_version,
            lease_expires_at=lease_until,
        )
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        await db.rollback()
        return "busy", None
    await db.commit()
    return "claimed", {
        "version": claimed_version,
        "page_id": job.page_id,
        "source_locale": job.source_locale,
        "target_locale": job.target_locale,
        "billing_subject": job.billing_subject,
        "expected_updated_at": job.expected_updated_at,
        "chunks_payload": list(job.chunks_payload or []),
        "translated_chunks": dict(job.translated_chunks or {}),
        "base_snapshot": dict(job.base_snapshot or {}),
    }


async def _fail_job(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: int,
    version: int,
    code: str,
    detail: str | None = None,
) -> None:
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


async def _finalize_job(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: int,
    state: dict[str, Any],
) -> str:
    chunks: list[dict[str, Any]] = state["chunks_payload"]
    translated_map: dict[str, list[str]] = state["translated_chunks"]
    all_paths: list[FieldPath] = []
    all_translations: list[str | None] = []
    for chunk in chunks:
        all_paths.extend(chunk["paths"])
        all_translations.extend(translated_map.get(str(chunk["index"]), []))

    applied = apply_page_draft(state["base_snapshot"], all_paths, all_translations)

    page = await db.get(Page, state["page_id"], populate_existing=True)
    if page is None or page.deleted_at is not None:
        await _fail_job(
            db,
            tenant_id=tenant_id,
            job_id=job_id,
            version=state["version"],
            code="page_not_found",
        )
        return "failed"

    expected = _normalize_to_utc(state["expected_updated_at"])
    actual = _normalize_to_utc(page.updated_at)
    if expected is not None and actual != expected:
        await _fail_job(
            db,
            tenant_id=tenant_id,
            job_id=job_id,
            version=state["version"],
            code="conflict",
        )
        return "failed"

    # Write ONLY draft fields; never change status, published_data, locale, or slug.
    if "title" in applied and isinstance(applied["title"], str):
        page.title = applied["title"]
    if "meta_title" in applied:
        page.meta_title = applied["meta_title"]
    if "meta_description" in applied:
        page.meta_description = applied["meta_description"]
    if "draft_data" in applied and isinstance(applied["draft_data"], dict):
        page.draft_data = applied["draft_data"]
    page.updated_at = datetime.now(UTC)
    db.add(page)

    res = await db.execute(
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
    if res.rowcount != 1:
        await db.rollback()
        return "busy"
    await db.commit()
    return "done"


async def run_translation_job_async(
    session_factory: Any,
    *,
    tenant_id: str,
    job_id: int,
    now: datetime | None = None,
) -> str:
    """Execute at most one uncompleted chunk of ``job_id`` under ``tenant_scope``."""
    from sm_ai.contracts import AiCallError, call

    current_time = now or datetime.now(UTC)
    with tenant_scope(tenant_id):
        async with session_factory() as db:
            outcome, state = await _claim_slice(
                db, tenant_id=tenant_id, job_id=job_id, now=current_time
            )
            if outcome != "claimed" or state is None:
                return outcome

        chunks: list[dict[str, Any]] = state["chunks_payload"]
        translated_map: dict[str, list[str]] = state["translated_chunks"]
        next_chunk = next(
            (c for c in chunks if str(c["index"]) not in translated_map),
            None,
        )

        if next_chunk is None:
            async with session_factory() as db:
                return await _finalize_job(db, tenant_id=tenant_id, job_id=job_id, state=state)

        prompt = build_translation_prompt(
            next_chunk["strings"],
            target_locale=state["target_locale"],
            source_locale=state["source_locale"],
        )
        try:
            result = await call(
                prompt,
                TranslationChunkOutput,
                tier="chat",
                temperature=0.1,
                tenant_id=state["billing_subject"],
                billing_subject=state["billing_subject"],
                idempotency_key=next_chunk["idempotency_key"],
                source=SOURCE_NAME,
                session_factory=session_factory,
            )
            if len(result.output.translations) != len(next_chunk["strings"]):
                raise AiCallError("invalid_output")
        except AiCallError as exc:
            async with session_factory() as db:
                await _fail_job(
                    db,
                    tenant_id=tenant_id,
                    job_id=job_id,
                    version=state["version"],
                    code=exc.code,
                )
            return "failed"
        except Exception as exc:
            logger.warning(
                "pagebuilder translation job %s failed unexpectedly (%s)",
                job_id,
                type(exc).__name__,
            )
            async with session_factory() as db:
                await _fail_job(
                    db,
                    tenant_id=tenant_id,
                    job_id=job_id,
                    version=state["version"],
                    code="ai_error",
                )
            return "failed"

        translated_map[str(next_chunk["index"])] = list(result.output.translations)
        done_count = len(translated_map)
        next_version = state["version"] + 1
        has_more = done_count < len(chunks)

        async with session_factory() as db:
            res = await db.execute(
                update(PageTranslationJob)
                .where(
                    PageTranslationJob.id == job_id,
                    PageTranslationJob.tenant_id == tenant_id,
                    PageTranslationJob.version == state["version"],
                )
                .values(
                    translated_chunks=translated_map,
                    completed_chunks=done_count,
                    model_name=result.model_name,
                    status="pending" if has_more else "running",
                    lease_expires_at=(
                        None if has_more else current_time + timedelta(seconds=LEASE_SECONDS)
                    ),
                    version=next_version,
                )
                .execution_options(synchronize_session=False)
            )
            if res.rowcount != 1:
                await db.rollback()
                return "busy"
            await db.commit()

        if has_more:
            return "more"

        state["version"] = next_version
        state["translated_chunks"] = translated_map
        async with session_factory() as db:
            return await _finalize_job(db, tenant_id=tenant_id, job_id=job_id, state=state)
