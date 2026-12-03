"""Launching and polling durable bulk AI alt-text suggestion jobs.

Persists every job in ``MediaAltTextJob`` before dispatching to Celery so
polling works immediately after enqueue and regardless of ``background_tasks``
execution-tracking settings.
"""

from __future__ import annotations

import uuid
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from pagebuilder.contracts.schemas import BulkAltTextItem, BulkAltTextJobRead
from pagebuilder.media.ai_bulk import count_missing_alt_text, run_bulk_suggest_alt_text_async
from pagebuilder.models import MediaAltTextJob
from pagebuilder.task_config import QUEUE_DEFAULT

JobStatus = Literal["queued", "running", "succeeded", "failed"]


def celery_eager() -> bool:
    """Whether Celery runs tasks inline (tests, dev without a broker, or no Celery)."""
    if find_spec("celery") is None:
        return True
    from celery import current_app

    return bool(current_app.conf.task_always_eager)


def _enqueue_celery(
    *,
    job_id: str,
    tenant_id: str,
    billing_subject: str,
    locale: str,
    folder: str | None,
    unfiled_only: bool,
    limit: int,
) -> str:
    from pagebuilder.tasks import bulk_suggest_alt_text

    async_result = bulk_suggest_alt_text.s(
        tenant_id,
        locale,
        job_id,
        billing_subject=billing_subject,
        folder=folder,
        unfiled_only=unfiled_only,
        limit=limit,
    ).apply_async(queue=QUEUE_DEFAULT, task_id=job_id)  # pyright: ignore[reportCallIssue]
    return str(async_result.id or job_id)


def _to_read(job: MediaAltTextJob) -> BulkAltTextJobRead:
    status_val: JobStatus = (
        cast(JobStatus, job.status)
        if job.status in ("queued", "running", "succeeded", "failed")
        else "failed"
    )
    items = [BulkAltTextItem.model_validate(s) for s in (job.suggestions or [])]
    return BulkAltTextJobRead(
        job_id=job.id,
        status=status_val,
        locale=job.locale,
        total=job.total,
        processed=job.processed,
        suggestions=items,
        error=job.error,
    )


async def launch_bulk_suggest(
    *,
    session_factory: Any,
    db: AsyncSession,
    tenant_id: str,
    billing_subject: str,
    locale: str,
    media_root: Path,
    media_url_prefix: str,
    folder: str | None = None,
    unfiled_only: bool = False,
    limit: int = 50,
) -> BulkAltTextJobRead:
    """Persist a bulk suggestion job and dispatch it (inline when eager, Celery otherwise)."""
    job_id = uuid.uuid4().hex
    total = await count_missing_alt_text(db, folder=folder, unfiled_only=unfiled_only)
    capped_total = min(total, limit)

    job = MediaAltTextJob(
        id=job_id,
        status="succeeded" if capped_total == 0 else "queued",
        locale=locale,
        folder=folder,
        total=capped_total,
        processed=0,
        suggestions=[],
        claimed_asset_ids=[],
    )
    db.add(job)
    # Commit before enqueuing so a separate worker process or immediate poll
    # sees the row right away.
    await db.commit()

    if capped_total == 0:
        return _to_read(job)

    if not celery_eager():
        _enqueue_celery(
            job_id=job_id,
            tenant_id=tenant_id,
            billing_subject=billing_subject,
            locale=locale,
            folder=folder,
            unfiled_only=unfiled_only,
            limit=limit,
        )
        return _to_read(job)

    await run_bulk_suggest_alt_text_async(
        session_factory,
        tenant_id=tenant_id,
        billing_subject=billing_subject,
        locale=locale,
        run_id=job_id,
        media_root=media_root,
        media_url_prefix=media_url_prefix,
        folder=folder,
        unfiled_only=unfiled_only,
        limit=limit,
    )
    await db.refresh(job)
    return _to_read(job)


async def get_bulk_job(
    db: AsyncSession,
    *,
    job_id: str,
) -> BulkAltTextJobRead | None:
    """Fetch a bulk suggestion job in the currently bound tenant scope."""
    job = await db.get(MediaAltTextJob, job_id)
    if job is None:
        return None
    return _to_read(job)
