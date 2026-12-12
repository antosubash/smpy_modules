"""Atomic compare-and-swap (CAS) lease and claim store for ``MediaAltTextJob``.

Every transition uses a conditional SQL ``UPDATE`` on ``(id, tenant_id,
lease_owner, version)`` so overlapping deliveries work identically on SQLite
and Postgres without race conditions or premature finalization.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from pagebuilder.contracts.schemas import BulkAltTextItem
from pagebuilder.models import MediaAltTextJob

TERMINAL_STATUSES = frozenset({"succeeded", "failed"})
LEASE_TTL = timedelta(seconds=120)
LEASE_HEARTBEAT_SECONDS = 30.0
_CAS_RETRIES = 5


def utcnow() -> datetime:
    return datetime.now(UTC)


def job_summary(job: MediaAltTextJob) -> dict[str, Any]:
    return {
        "locale": job.locale,
        "total": job.total,
        "processed": job.processed,
        "suggestions": list(job.suggestions or []),
        "error": job.error,
    }


async def acquire_job_lease(
    session_factory: Any,
    *,
    run_id: str,
    tenant_id: str,
    locale: str,
    folder: str | None,
    total: int,
    lease_owner: str,
) -> tuple[bool, dict[str, Any] | None]:
    """Atomically acquire exclusive execution of *run_id* via SQL CAS."""
    now = utcnow()
    lease_until = now + LEASE_TTL
    async with session_factory() as db:
        existing = await db.get(MediaAltTextJob, run_id)
        if existing is None:
            job = MediaAltTextJob(
                id=run_id,
                status="running",
                locale=locale,
                folder=folder,
                total=total,
                processed=0,
                version=1,
                lease_owner=lease_owner,
                lease_until=lease_until,
                suggestions=[],
                claimed_asset_ids=[],
            )
            db.add(job)
            try:
                await db.commit()
                return True, None
            except IntegrityError:
                await db.rollback()

    async with session_factory() as db:
        stmt = (
            update(MediaAltTextJob)
            .where(col(MediaAltTextJob.id) == run_id)
            .where(col(MediaAltTextJob.tenant_id) == tenant_id)
            .where(
                (col(MediaAltTextJob.status) == "queued")
                | (
                    (col(MediaAltTextJob.status) == "running")
                    & (
                        col(MediaAltTextJob.lease_until).is_(None)
                        | (col(MediaAltTextJob.lease_until) < now)
                    )
                )
            )
            .values(
                status="running",
                lease_owner=lease_owner,
                lease_until=lease_until,
                version=col(MediaAltTextJob.version) + 1,
                total=case(
                    (col(MediaAltTextJob.total) < total, total),
                    else_=col(MediaAltTextJob.total),
                ),
            )
            .execution_options(synchronize_session=False)
        )
        res = await db.execute(stmt)
        if res.rowcount == 1:
            await db.commit()
            return True, None
        await db.rollback()
        job = await db.get(MediaAltTextJob, run_id)
        return False, (job_summary(job) if job is not None else None)


async def claim_asset(
    session_factory: Any,
    *,
    run_id: str,
    tenant_id: str,
    lease_owner: str,
    asset_id: int,
) -> bool:
    """Atomically claim *asset_id* via CAS before invoking the vision provider."""
    for _ in range(_CAS_RETRIES):
        async with session_factory() as db:
            job = await db.get(MediaAltTextJob, run_id)
            if job is None or job.status in TERMINAL_STATUSES or job.lease_owner != lease_owner:
                return False
            claimed = list(job.claimed_asset_ids or [])
            if asset_id in claimed:
                return False
            stmt = (
                update(MediaAltTextJob)
                .where(col(MediaAltTextJob.id) == run_id)
                .where(col(MediaAltTextJob.tenant_id) == tenant_id)
                .where(col(MediaAltTextJob.lease_owner) == lease_owner)
                .where(col(MediaAltTextJob.version) == job.version)
                .values(
                    claimed_asset_ids=[*claimed, asset_id],
                    lease_until=utcnow() + LEASE_TTL,
                    version=job.version + 1,
                )
                .execution_options(synchronize_session=False)
            )
            res = await db.execute(stmt)
            if res.rowcount == 1:
                await db.commit()
                return True
            await db.rollback()
    return False


async def record_item(
    session_factory: Any,
    *,
    run_id: str,
    tenant_id: str,
    lease_owner: str,
    item: BulkAltTextItem,
) -> tuple[int, int] | None:
    """Persist one suggestion item via CAS while holding *lease_owner*."""
    for _ in range(_CAS_RETRIES):
        async with session_factory() as db:
            job = await db.get(MediaAltTextJob, run_id)
            if job is None or job.lease_owner != lease_owner:
                return None
            suggestions = [*list(job.suggestions or []), item.model_dump()]
            stmt = (
                update(MediaAltTextJob)
                .where(col(MediaAltTextJob.id) == run_id)
                .where(col(MediaAltTextJob.tenant_id) == tenant_id)
                .where(col(MediaAltTextJob.lease_owner) == lease_owner)
                .where(col(MediaAltTextJob.version) == job.version)
                .values(
                    suggestions=suggestions,
                    processed=len(suggestions),
                    lease_until=utcnow() + LEASE_TTL,
                    version=job.version + 1,
                )
                .execution_options(synchronize_session=False)
            )
            res = await db.execute(stmt)
            if res.rowcount == 1:
                await db.commit()
                return len(suggestions), job.total
            await db.rollback()
    return None


async def finish_job(
    session_factory: Any,
    *,
    run_id: str,
    tenant_id: str,
    lease_owner: str,
    top_error: str | None,
) -> dict[str, Any]:
    """Finalize *run_id* only while *lease_owner* holds it; never succeed with unfinished claims."""
    empty: dict[str, Any] = {
        "locale": "",
        "total": 0,
        "processed": 0,
        "suggestions": [],
        "error": top_error,
    }
    for _ in range(_CAS_RETRIES):
        async with session_factory() as db:
            job = await db.get(MediaAltTextJob, run_id)
            if job is None:
                return empty
            if job.lease_owner != lease_owner:
                return job_summary(job)
            suggestions = list(job.suggestions or [])
            recorded_ids = {int(s["asset_id"]) for s in suggestions if "asset_id" in s}
            unfinished = set(job.claimed_asset_ids or []) - recorded_ids
            has_any_success = any(bool(s.get("suggested_alt_text")) for s in suggestions)
            final_error = top_error or ("ai_error" if unfinished else None)
            final_status = (
                "failed" if (unfinished or (final_error and not has_any_success)) else "succeeded"
            )
            stmt = (
                update(MediaAltTextJob)
                .where(col(MediaAltTextJob.id) == run_id)
                .where(col(MediaAltTextJob.tenant_id) == tenant_id)
                .where(col(MediaAltTextJob.lease_owner) == lease_owner)
                .where(col(MediaAltTextJob.version) == job.version)
                .values(
                    status=final_status,
                    error=final_error,
                    lease_owner=None,
                    lease_until=None,
                    version=job.version + 1,
                )
                .execution_options(synchronize_session=False)
            )
            res = await db.execute(stmt)
            if res.rowcount == 1:
                await db.commit()
                from pagebuilder.core import live

                live.broadcast_bulk_alt_text_sync(
                    run_id,
                    event=(
                        live.REALTIME_EVENT_FAILED
                        if final_status == "failed"
                        else live.REALTIME_EVENT_COMPLETED
                    ),
                    tenant_id=tenant_id,
                )
                return {
                    "locale": job.locale,
                    "total": job.total,
                    "processed": len(suggestions),
                    "suggestions": suggestions,
                    "error": final_error,
                }
            await db.rollback()
    async with session_factory() as db:
        job = await db.get(MediaAltTextJob, run_id)
        return job_summary(job) if job is not None else empty


async def renew_job_lease(
    session_factory: Any,
    *,
    run_id: str,
    tenant_id: str,
    lease_owner: str,
) -> bool:
    """Extend ``lease_until`` while *lease_owner* still owns the running job."""
    async with session_factory() as db:
        stmt = (
            update(MediaAltTextJob)
            .where(col(MediaAltTextJob.id) == run_id)
            .where(col(MediaAltTextJob.tenant_id) == tenant_id)
            .where(col(MediaAltTextJob.status) == "running")
            .where(col(MediaAltTextJob.lease_owner) == lease_owner)
            .values(lease_until=utcnow() + LEASE_TTL)
            .execution_options(synchronize_session=False)
        )
        res = await db.execute(stmt)
        await db.commit()
        return bool(res.rowcount == 1)
