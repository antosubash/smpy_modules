"""Processing completion and failure notification hooks for Images."""

from __future__ import annotations

import hashlib
import logging
import uuid
from functools import partial
from typing import Any

from simple_module_db.engine.callbacks import register_on_commit
from sqlalchemy import select
from sqlmodel import col

from sm_images.core.notifications.format import (
    format_collection_batch,
    format_import_terminal,
    format_regroup_terminal,
)
from sm_images.core.notifications.queries import collect_batch_state, fetch_one
from sm_images.core.notifications.runtime import (
    collection_link,
    localized_text,
    notifications_available,
    resolve_notification_locale,
    send_safe,
)
from sm_images.models import Collection, ImportJob, RegroupJob
from sm_images.models.enums import JobStatus
from sm_images.models.regroup_job import COMPLETED as REGROUP_COMPLETED
from sm_images.models.regroup_job import FAILED as REGROUP_FAILED
from sm_images.pipeline.runtime import Runtime

__all__ = [
    "notify_collection_processed",
    "notify_import_terminal",
    "notify_regroup_terminal",
    "schedule_collection_processed_notification",
]

logger = logging.getLogger(__name__)


def _resolve_target(
    actor: str | None,
    owner_id: str | None,
    coll_name: str | None,
    *,
    locale: str,
) -> tuple[str, str] | None:
    recipient = str(actor or "").strip() or str(owner_id or "").strip()
    if not recipient:
        return None
    fallback = localized_text("notifications", "fallback_collection", locale=locale)
    name = str(coll_name or "").strip() or fallback
    return recipient, name


def schedule_collection_processed_notification(
    db: Any, runtime: Runtime, tenant: str, collection_id: uuid.UUID
) -> None:
    """Queue a post-commit collection notification check when notifications are active."""
    if not notifications_available():
        return
    register_on_commit(
        db,
        partial(
            _notify_collection_processed,
            runtime,
            tenant,
            collection_id,
            available_checked=True,
        ),
    )


async def _notify_collection_processed(
    runtime: Runtime,
    tenant: str,
    collection_id: uuid.UUID,
    *,
    locale: str | None = None,
    available_checked: bool = False,
) -> None:
    if not available_checked and not notifications_available():
        return
    try:
        state = await collect_batch_state(runtime, tenant, collection_id)
    except Exception:
        logger.warning(
            "images.notifications.collection_lookup_failed collection=%s",
            collection_id,
            exc_info=True,
        )
        return
    if state is None:
        return
    lang = locale if locale is not None else await resolve_notification_locale()
    target = _resolve_target(None, state.owner_id, state.name, locale=lang)
    if target is None:
        return
    recipient, name = target
    kind, title, body = format_collection_batch(name, state.total, state.failed, locale=lang)
    raw_fp = (
        f"{state.total}:{state.gen_sum}:{state.all_gen_sum}:{state.max_img_ts}:"
        f"{state.max_img_id}:{state.max_run_id}:{state.max_run_ts}:{state.failed}"
    )
    digest = hashlib.sha256(raw_fp.encode()).hexdigest()[:16]
    await send_safe(
        tenant_id=tenant,
        recipient=recipient,
        kind=kind,
        title=title,
        body=body,
        link=collection_link(collection_id),
        dedupe_key=f"images:proc:{collection_id}:{digest}",
    )


async def notify_collection_processed(
    runtime: Runtime, tenant: str, collection_id: uuid.UUID
) -> None:
    """Check in an isolated post-commit session whether processing settled, then notify."""
    await _notify_collection_processed(runtime, tenant, collection_id)


async def notify_import_terminal(
    runtime: Runtime,
    tenant: str,
    job_id: uuid.UUID,
    generation: int,
    *,
    completed: bool,
    error_code: str | None = None,
    collection_id: uuid.UUID | None = None,
) -> None:
    """Notify the current run's actor (or collection owner) after an import finishes or fails."""
    if not notifications_available():
        return
    expected_status = JobStatus.COMPLETED if completed else JobStatus.FAILED
    stmt = (
        select(
            col(ImportJob.collection_id),
            col(ImportJob.run_as),
            col(ImportJob.done_count),
            col(ImportJob.duplicate_count),
            col(ImportJob.failed_count),
            col(Collection.name),
            col(Collection.owner_id),
        )
        .outerjoin(
            Collection,
            (col(Collection.id) == col(ImportJob.collection_id))
            & (col(Collection.tenant_id) == tenant),
        )
        .where(
            col(ImportJob.id) == job_id,
            col(ImportJob.tenant_id) == tenant,
            col(ImportJob.generation) == generation,
            col(ImportJob.status) == expected_status,
        )
    )
    row = await fetch_one(runtime, stmt, "import", job_id)
    if row is None:
        if collection_id is not None:
            await _notify_collection_processed(
                runtime, tenant, collection_id, available_checked=True
            )
        return
    cid, run_as, done_n, dup_n, fail_n, coll_name, owner_id = row
    locale = await resolve_notification_locale()
    target = _resolve_target(run_as, owner_id, coll_name, locale=locale)
    if target is not None:
        recipient, name = target
        kind, suffix, title, body = format_import_terminal(
            name,
            completed=completed,
            done_n=int(done_n or 0),
            dup_n=int(dup_n or 0),
            fail_n=int(fail_n or 0),
            error_code=error_code,
            locale=locale,
        )
        await send_safe(
            tenant_id=tenant,
            recipient=recipient,
            kind=kind,
            title=title,
            body=body,
            link=collection_link(cid),
            dedupe_key=f"images:import:{job_id}:g{generation}:{suffix}",
        )
    await _notify_collection_processed(runtime, tenant, cid, locale=locale, available_checked=True)


async def notify_regroup_terminal(
    runtime: Runtime,
    tenant: str,
    job_id: uuid.UUID,
    generation: int,
    *,
    status: str,
    error_code: str | None = None,
) -> None:
    """Notify the current run's actor (or collection owner) after a regroup completes or fails."""
    if status not in (REGROUP_COMPLETED, REGROUP_FAILED) or not notifications_available():
        return
    stmt = (
        select(
            col(RegroupJob.collection_id),
            col(RegroupJob.run_as),
            col(RegroupJob.assigned),
            col(RegroupJob.scanned),
            col(RegroupJob.dry_run),
            col(Collection.name),
            col(Collection.owner_id),
        )
        .outerjoin(
            Collection,
            (col(Collection.id) == col(RegroupJob.collection_id))
            & (col(Collection.tenant_id) == tenant),
        )
        .where(
            col(RegroupJob.id) == job_id,
            col(RegroupJob.tenant_id) == tenant,
            col(RegroupJob.generation) == generation,
            col(RegroupJob.status) == status,
        )
    )
    row = await fetch_one(runtime, stmt, "regroup", job_id)
    if row is None:
        return
    cid, run_as, assigned, scanned, dry_run, coll_name, owner_id = row
    locale = await resolve_notification_locale()
    target = _resolve_target(run_as, owner_id, coll_name, locale=locale)
    if target is None:
        return
    recipient, name = target
    kind, title, body = format_regroup_terminal(
        name,
        completed=status == REGROUP_COMPLETED,
        dry_run=bool(dry_run),
        scanned=int(scanned or 0),
        assigned=int(assigned or 0),
        error_code=error_code,
        locale=locale,
    )
    await send_safe(
        tenant_id=tenant,
        recipient=recipient,
        kind=kind,
        title=title,
        body=body,
        link=collection_link(cid),
        dedupe_key=f"images:regroup:{job_id}:g{generation}:{status}",
    )
