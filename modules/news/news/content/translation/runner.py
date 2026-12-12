"""Durable, replay-safe runner for AI article draft translation jobs (#393)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from news.content.translation._finalize import _normalize_to_utc, fail_job, finalize_job
from news.content.translation.chunking import (
    TranslationChunkOutput,
    build_translation_prompt,
    verify_and_unmask_chunk,
)
from news.core.tenancy import tenant_scope
from news.models import ArticleTranslationJob

logger = logging.getLogger(__name__)

LEASE_SECONDS = 120
HEARTBEAT_INTERVAL_SECONDS = 30.0
SOURCE_NAME = "news:translate_draft"
_TERMINAL = frozenset({"completed", "failed"})


async def _claim_job(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: int,
    now: datetime,
) -> tuple[str, dict[str, Any] | None]:
    job = await db.get(ArticleTranslationJob, job_id)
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
        update(ArticleTranslationJob)
        .where(
            ArticleTranslationJob.id == job_id,
            ArticleTranslationJob.tenant_id == tenant_id,
            ArticleTranslationJob.version == job.version,
            ArticleTranslationJob.status.in_(["pending", "running"]),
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
        "article_id": job.article_id,
        "source_locale": job.source_locale,
        "target_locale": job.target_locale,
        "billing_subject": job.billing_subject,
        "expected_updated_at": job.expected_updated_at,
        "chunks_payload": deepcopy(list(job.chunks_payload or [])),
        "translated_chunks": dict(job.translated_chunks or {}),
        "base_snapshot": dict(job.base_snapshot or {}),
    }


async def _lease_heartbeat(
    session_factory: Any,
    *,
    tenant_id: str,
    job_id: int,
    version: int,
) -> None:
    """Periodically extend ``lease_expires_at`` while a provider call is in flight."""
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
        with tenant_scope(tenant_id):
            async with session_factory() as db:
                await db.execute(
                    update(ArticleTranslationJob)
                    .where(
                        ArticleTranslationJob.id == job_id,
                        ArticleTranslationJob.tenant_id == tenant_id,
                        ArticleTranslationJob.version == version,
                        ArticleTranslationJob.status == "running",
                    )
                    .values(
                        lease_expires_at=datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
                    )
                    .execution_options(synchronize_session=False)
                )
                await db.commit()


async def run_translation_job_async(
    session_factory: Any,
    *,
    tenant_id: str,
    job_id: int,
    now: datetime | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> str:
    """Process all remaining chunks of ``job_id`` sequentially under ``tenant_scope``."""
    from sm_ai.contracts import AiCallError, call

    current_time = now or datetime.now(UTC)
    with tenant_scope(tenant_id):
        async with session_factory() as db:
            outcome, state = await _claim_job(
                db, tenant_id=tenant_id, job_id=job_id, now=current_time
            )
            if outcome != "claimed" or state is None:
                return outcome

        chunks: list[dict[str, Any]] = state["chunks_payload"]
        translated_map: dict[str, list[str]] = state["translated_chunks"]

        while True:
            next_chunk = next(
                (c for c in chunks if str(c["index"]) not in translated_map),
                None,
            )
            if next_chunk is None:
                async with session_factory() as db:
                    return await finalize_job(
                        db, tenant_id=tenant_id, job_id=job_id, state=state
                    )

            # Never repeat a chunk that was already durably claimed before a crash/replay.
            if next_chunk.get("claimed"):
                async with session_factory() as db:
                    await fail_job(
                        db,
                        tenant_id=tenant_id,
                        job_id=job_id,
                        version=state["version"],
                        code="chunk_interrupted",
                    )
                return "failed"

            # Durably persist the per-chunk claim under CAS before calling the provider.
            next_chunk["claimed"] = True
            claim_version = state["version"] + 1
            async with session_factory() as db:
                claim_res = await db.execute(
                    update(ArticleTranslationJob)
                    .where(
                        ArticleTranslationJob.id == job_id,
                        ArticleTranslationJob.tenant_id == tenant_id,
                        ArticleTranslationJob.version == state["version"],
                    )
                    .values(
                        chunks_payload=deepcopy(chunks),
                        lease_expires_at=datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS),
                        version=claim_version,
                    )
                    .execution_options(synchronize_session=False)
                )
                if claim_res.rowcount != 1:
                    await db.rollback()
                    return "busy"
                await db.commit()
            state["version"] = claim_version

            prompt = build_translation_prompt(
                next_chunk["strings"],
                target_locale=state["target_locale"],
                source_locale=state["source_locale"],
            )
            heartbeat = asyncio.create_task(
                _lease_heartbeat(
                    session_factory,
                    tenant_id=tenant_id,
                    job_id=job_id,
                    version=state["version"],
                )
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
                try:
                    unmasked = verify_and_unmask_chunk(
                        next_chunk, list(result.output.translations)
                    )
                except ValueError as err:
                    raise AiCallError("invalid_output") from err
            except AiCallError as exc:
                async with session_factory() as db:
                    await fail_job(
                        db,
                        tenant_id=tenant_id,
                        job_id=job_id,
                        version=state["version"],
                        code=exc.code,
                    )
                return "failed"
            except Exception as exc:
                logger.warning(
                    "news translation job %s failed unexpectedly (%s)",
                    job_id,
                    type(exc).__name__,
                )
                async with session_factory() as db:
                    await fail_job(
                        db,
                        tenant_id=tenant_id,
                        job_id=job_id,
                        version=state["version"],
                        code="ai_error",
                    )
                return "failed"
            finally:
                heartbeat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await heartbeat

            translated_map[str(next_chunk["index"])] = unmasked
            done_count = len(translated_map)
            next_version = state["version"] + 1
            async with session_factory() as db:
                save_res = await db.execute(
                    update(ArticleTranslationJob)
                    .where(
                        ArticleTranslationJob.id == job_id,
                        ArticleTranslationJob.tenant_id == tenant_id,
                        ArticleTranslationJob.version == state["version"],
                    )
                    .values(
                        translated_chunks=dict(translated_map),
                        completed_chunks=done_count,
                        model_name=result.model_name,
                        status="running",
                        lease_expires_at=datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS),
                        version=next_version,
                    )
                    .execution_options(synchronize_session=False)
                )
                if save_res.rowcount != 1:
                    await db.rollback()
                    return "busy"
                await db.commit()
            state["version"] = next_version
            state["translated_chunks"] = translated_map
            if on_progress is not None:
                on_progress(done_count, len(chunks))
