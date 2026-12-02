"""Launching and polling bulk AI alt-text suggestion jobs.

Dispatches to Celery when a worker broker is active, or runs inline and caches
the tenant-scoped result in memory when Celery is eager (tests, brokerless dev).
"""

from __future__ import annotations

import uuid
from collections import OrderedDict
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from pagebuilder.contracts.schemas import BulkAltTextItem, BulkAltTextJobRead
from pagebuilder.media.ai_bulk import count_missing_alt_text, run_bulk_suggest_alt_text_async
from pagebuilder.task_config import BULK_SUGGEST_ALT_TEXT, QUEUE_DEFAULT

_MAX_EAGER_CACHE = 64
#: Tenant-scoped in-memory results for eager/inline runs (tests and brokerless dev).
_EAGER_JOBS: OrderedDict[tuple[str, str], BulkAltTextJobRead] = OrderedDict()


def _remember_eager_job(tenant_id: str, job: BulkAltTextJobRead) -> None:
    key = (tenant_id, job.job_id)
    _EAGER_JOBS[key] = job
    _EAGER_JOBS.move_to_end(key)
    while len(_EAGER_JOBS) > _MAX_EAGER_CACHE:
        _EAGER_JOBS.popitem(last=False)


def clear_eager_jobs() -> None:
    """Clear the eager-mode job cache (used by tests)."""
    _EAGER_JOBS.clear()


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
        folder=folder,
        unfiled_only=unfiled_only,
        limit=limit,
    ).apply_async(queue=QUEUE_DEFAULT, task_id=job_id)  # pyright: ignore[reportCallIssue]
    return str(async_result.id or job_id)


async def launch_bulk_suggest(
    *,
    session_factory: Any,
    db: AsyncSession,
    tenant_id: str,
    locale: str,
    media_root: Path,
    media_url_prefix: str,
    folder: str | None = None,
    unfiled_only: bool = False,
    limit: int = 50,
) -> BulkAltTextJobRead:
    """Start a bulk suggestion job (inline when eager, Celery task otherwise)."""
    job_id = uuid.uuid4().hex
    total = await count_missing_alt_text(db, folder=folder, unfiled_only=unfiled_only)
    capped_total = min(total, limit)
    if capped_total == 0:
        job = BulkAltTextJobRead(
            job_id=job_id,
            status="succeeded",
            locale=locale,
            total=0,
            processed=0,
            suggestions=[],
        )
        _remember_eager_job(tenant_id, job)
        return job

    if not celery_eager():
        enqueued_id = _enqueue_celery(
            job_id=job_id,
            tenant_id=tenant_id,
            locale=locale,
            folder=folder,
            unfiled_only=unfiled_only,
            limit=limit,
        )
        return BulkAltTextJobRead(
            job_id=enqueued_id,
            status="queued",
            locale=locale,
            total=capped_total,
            processed=0,
            suggestions=[],
        )

    payload = await run_bulk_suggest_alt_text_async(
        session_factory,
        tenant_id=tenant_id,
        locale=locale,
        run_id=job_id,
        media_root=media_root,
        media_url_prefix=media_url_prefix,
        folder=folder,
        unfiled_only=unfiled_only,
        limit=limit,
    )
    items = [BulkAltTextItem.model_validate(s) for s in payload.get("suggestions", [])]
    top_error = payload.get("error")
    has_any_success = any(item.suggested_alt_text for item in items)
    job_status: Literal["succeeded", "failed"] = (
        "failed" if (top_error and not has_any_success) else "succeeded"
    )
    job = BulkAltTextJobRead(
        job_id=job_id,
        status=job_status,
        locale=str(payload.get("locale", locale)),
        total=int(payload.get("total", 0)),
        processed=int(payload.get("processed", 0)),
        suggestions=items,
        error=str(top_error) if top_error else None,
    )
    _remember_eager_job(tenant_id, job)
    return job


def _map_execution_status(raw: str) -> Literal["queued", "running", "succeeded", "failed"]:
    lowered = str(raw).lower()
    if lowered in ("queued", "pending", "retrying"):
        return "queued"
    if lowered in ("running", "started"):
        return "running"
    if lowered in ("succeeded", "success"):
        return "succeeded"
    return "failed"


async def get_bulk_job(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_id: str,
) -> BulkAltTextJobRead | None:
    """Fetch a bulk suggestion job scoped strictly to *tenant_id*."""
    cached = _EAGER_JOBS.get((tenant_id, job_id))
    if cached is not None:
        return cached

    if celery_eager() or find_spec("background_tasks") is None:
        return None

    from background_tasks.models import TaskExecution

    stmt = (
        select(TaskExecution)
        .where(col(TaskExecution.celery_task_id) == job_id)
        .where(col(TaskExecution.task_name) == BULK_SUGGEST_ALT_TEXT)
        .where(col(TaskExecution.tenant_id) == tenant_id)
    )
    try:
        row = (await db.execute(stmt)).scalar_one_or_none()
    except (OperationalError, ProgrammingError):
        return None
    if row is None:
        return None

    mapped_status = _map_execution_status(str(row.status))
    result = row.result if isinstance(row.result, dict) else {}
    raw_list = result.get("suggestions")
    raw_suggestions = raw_list if isinstance(raw_list, list) else []
    items = [BulkAltTextItem.model_validate(s) for s in raw_suggestions]
    locale = str(result.get("locale") or (row.args[1] if len(row.args or ()) > 1 else ""))
    total = int(result.get("total") or row.progress_total or len(items))
    processed = int(result.get("processed") or row.progress_current or len(items))
    error = result.get("error") or (row.exception_type if mapped_status == "failed" else None)

    return BulkAltTextJobRead(
        job_id=job_id,
        status=mapped_status,
        locale=locale,
        total=total,
        processed=processed,
        suggestions=items,
        error=str(error) if error else None,
    )
