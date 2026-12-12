"""Processing completion and failure notification hooks for Images."""

from __future__ import annotations

import logging
import uuid
from functools import partial
from typing import Any, Final

from simple_module_db import finalize_session
from simple_module_db.engine.callbacks import register_on_commit
from sqlalchemy import func, select
from sqlmodel import col

from sm_images.core.notifications import (
    KIND_PROCESSING_FAILED,
    KIND_PROCESSING_FINISHED,
    collection_link,
    plural,
    send_safe,
)
from sm_images.models import Collection, Image, ImportJob, RegroupJob, StepRun
from sm_images.models.enums import JobStatus, StepStatus
from sm_images.models.regroup_job import COMPLETED as REGROUP_COMPLETED
from sm_images.models.regroup_job import FAILED as REGROUP_FAILED

__all__ = [
    "notify_import_terminal",
    "notify_regroup_terminal",
    "schedule_collection_processed_notification",
]

logger = logging.getLogger(__name__)

_ACTIVE_IMPORTS: Final = (
    JobStatus.PENDING,
    JobStatus.STAGING,
    JobStatus.RUNNING,
    JobStatus.RESETTING,
)


async def _fetch_one(runtime: Any, stmt: Any, label: str, job_id: uuid.UUID) -> Any | None:
    try:
        async with runtime.session_factory() as db:
            row = (await db.execute(stmt)).first()
            await finalize_session(db)
        return row
    except Exception:
        logger.warning("images.notifications.%s_lookup_failed job=%s", label, job_id, exc_info=True)
        return None


async def schedule_collection_processed_notification(
    db: Any, tenant: str, collection_id: uuid.UUID
) -> None:
    """Queue a collection-level notification after commit once no unprocessed images remain."""
    live = (
        col(Image.collection_id) == collection_id,
        col(Image.tenant_id) == tenant,
        col(Image.is_deleted).is_(False),
    )
    unprocessed = select(col(Image.id)).where(
        *live, col(Image.processed_generation) < col(Image.processing_generation)
    )
    if (await db.execute(unprocessed.limit(1))).first() is not None:
        return
    active_import = select(col(ImportJob.id)).where(
        col(ImportJob.collection_id) == collection_id,
        col(ImportJob.tenant_id) == tenant,
        col(ImportJob.status).in_(_ACTIVE_IMPORTS),
    )
    if (await db.execute(active_import.limit(1))).first() is not None:
        return
    coll = (
        await db.execute(
            select(col(Collection.name), col(Collection.owner_id)).where(
                col(Collection.id) == collection_id,
                col(Collection.tenant_id) == tenant,
                col(Collection.is_deleted).is_(False),
            )
        )
    ).first()
    if coll is None or not str(coll[1] or "").strip():
        return
    name, owner_id = str(coll[0] or "").strip() or "collection", str(coll[1]).strip()

    agg = (
        await db.execute(
            select(
                func.count(col(Image.id)),
                func.coalesce(func.sum(col(Image.processed_generation)), 0),
            ).where(*live)
        )
    ).one()
    total, gen_sum = int(agg[0] or 0), int(agg[1] or 0)
    if total <= 0:
        return

    failed_stmt = (
        select(func.count(func.distinct(col(Image.id))))
        .join(StepRun, col(StepRun.image_id) == col(Image.id))
        .where(*live, col(StepRun.tenant_id) == tenant, col(StepRun.status) == StepStatus.FAILED)
    )
    failed = int((await db.execute(failed_stmt)).scalar_one() or 0)
    if failed > 0:
        kind = KIND_PROCESSING_FAILED
        title = f"Image processing failed for {name}"
        body = f"{plural(failed, 'image', 'images')} of {total} failed processing."
    else:
        kind = KIND_PROCESSING_FINISHED
        title = f"Image processing finished for {name}"
        body = f"{plural(total, 'image', 'images')} finished processing."

    register_on_commit(
        db,
        partial(
            send_safe,
            tenant_id=tenant,
            recipient=owner_id,
            kind=kind,
            title=title,
            body=body,
            link=collection_link(collection_id),
            dedupe_key=f"images:proc:{collection_id}:{gen_sum}",
        ),
    )


async def notify_import_terminal(
    runtime: Any,
    tenant: str,
    job_id: uuid.UUID,
    generation: int,
    *,
    completed: bool,
    error_code: str | None = None,
) -> None:
    """Notify the job starter (or collection owner) after an import job finishes or fails."""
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
        .where(col(ImportJob.id) == job_id, col(ImportJob.tenant_id) == tenant)
    )
    row = await _fetch_one(runtime, stmt, "import", job_id)
    if row is None:
        return
    cid, run_as, done_n, dup_n, fail_n, coll_name, owner_id = row
    recipient = str(run_as or "").strip() or str(owner_id or "").strip()
    if not recipient:
        return
    name = str(coll_name or "").strip() or "collection"
    if not completed:
        kind, suffix = KIND_PROCESSING_FAILED, "failed"
        title = f"Image import failed for {name}"
        body = f"Import failed ({error_code})." if error_code else "Import failed."
    elif int(fail_n or 0) > 0:
        kind, suffix = KIND_PROCESSING_FAILED, "completed"
        title = f"Image import finished with errors for {name}"
        body = f"Imported {plural(int(done_n or 0), 'image', 'images')}; {int(fail_n)} failed."
    else:
        kind, suffix = KIND_PROCESSING_FINISHED, "completed"
        title = f"Image import finished for {name}"
        parts = [f"Imported {plural(int(done_n or 0), 'image', 'images')}."]
        if int(dup_n or 0) > 0:
            parts.append(f"{plural(int(dup_n), 'duplicate', 'duplicates')} skipped.")
        body = " ".join(parts)
    await send_safe(
        tenant_id=tenant,
        recipient=recipient,
        kind=kind,
        title=title,
        body=body,
        link=collection_link(cid),
        dedupe_key=f"images:import:{job_id}:g{generation}:{suffix}",
    )


async def notify_regroup_terminal(
    runtime: Any,
    tenant: str,
    job_id: uuid.UUID,
    generation: int,
    *,
    status: str,
    error_code: str | None = None,
) -> None:
    """Notify the job starter (or collection owner) after a regroup job completes or fails."""
    if status not in (REGROUP_COMPLETED, REGROUP_FAILED):
        return
    stmt = (
        select(
            col(RegroupJob.collection_id),
            col(RegroupJob.run_as),
            col(RegroupJob.assigned),
            col(RegroupJob.scanned),
            col(Collection.name),
            col(Collection.owner_id),
        )
        .outerjoin(
            Collection,
            (col(Collection.id) == col(RegroupJob.collection_id))
            & (col(Collection.tenant_id) == tenant),
        )
        .where(col(RegroupJob.id) == job_id, col(RegroupJob.tenant_id) == tenant)
    )
    row = await _fetch_one(runtime, stmt, "regroup", job_id)
    if row is None:
        return
    cid, run_as, assigned, scanned, coll_name, owner_id = row
    recipient = str(run_as or "").strip() or str(owner_id or "").strip()
    if not recipient:
        return
    name = str(coll_name or "").strip() or "collection"
    if status == REGROUP_COMPLETED:
        kind = KIND_PROCESSING_FINISHED
        title = f"Image regroup finished for {name}"
        body = (
            f"Scanned {plural(int(scanned or 0), 'image', 'images')}; "
            f"assigned {int(assigned or 0)}."
        )
    else:
        kind = KIND_PROCESSING_FAILED
        title = f"Image regroup failed for {name}"
        body = f"Regroup failed ({error_code})." if error_code else "Regroup failed."
    await send_safe(
        tenant_id=tenant,
        recipient=recipient,
        kind=kind,
        title=title,
        body=body,
        link=collection_link(cid),
        dedupe_key=f"images:regroup:{job_id}:g{generation}:{status}",
    )
