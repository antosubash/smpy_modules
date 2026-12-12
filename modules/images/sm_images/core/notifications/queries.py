"""Database queries for Images notification hooks."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from simple_module_db import finalize_session
from sqlalchemy import func, select
from sqlmodel import col

from sm_images.ingest.imports.jobs import CLAIMABLE
from sm_images.models import Collection, Image, ImportJob, StepRun
from sm_images.models.enums import StepStatus
from sm_images.pipeline.advance import collection_config

__all__ = ["collect_batch_state", "fetch_one"]

logger = logging.getLogger(__name__)


async def fetch_one(runtime: Any, stmt: Any, label: str, job_id: uuid.UUID) -> Any | None:
    try:
        async with runtime.session_factory() as db:
            row = (await db.execute(stmt)).first()
            await finalize_session(db)
        return row
    except Exception:
        logger.warning("images.notifications.%s_lookup_failed job=%s", label, job_id, exc_info=True)
        return None


async def collect_batch_state(
    runtime: Any, tenant: str, collection_id: uuid.UUID
) -> tuple[str, str, int, int, int, int, int] | None:
    """Return ``(name, owner_id, total, gen_sum, max_run_id, max_ts, failed)`` if settled."""
    live = (
        col(Image.collection_id) == collection_id,
        col(Image.tenant_id) == tenant,
        col(Image.is_deleted).is_(False),
    )
    async with runtime.session_factory() as db:
        unprocessed = select(col(Image.id)).where(
            *live, col(Image.processed_generation) < col(Image.processing_generation)
        )
        if (await db.execute(unprocessed.limit(1))).first() is not None:
            await finalize_session(db)
            return None
        active_import = select(col(ImportJob.id)).where(
            col(ImportJob.collection_id) == collection_id,
            col(ImportJob.tenant_id) == tenant,
            col(ImportJob.status).in_(CLAIMABLE),
        )
        if (await db.execute(active_import.limit(1))).first() is not None:
            await finalize_session(db)
            return None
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
            await finalize_session(db)
            return None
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
            await finalize_session(db)
            return None
        run_agg = (
            await db.execute(
                select(
                    func.coalesce(func.max(col(StepRun.id)), 0),
                    func.max(col(StepRun.finished_at)),
                )
                .join(Image, col(StepRun.image_id) == col(Image.id))
                .where(*live, col(StepRun.tenant_id) == tenant)
            )
        ).one()
        max_run_id = int(run_agg[0] or 0)
        max_finished = run_agg[1]
        max_ts = int(max_finished.timestamp() * 1_000_000) if max_finished is not None else 0
        cfg = await collection_config(db, tenant, collection_id)
        relevant = set(cfg.enabled()) | set(cfg.prompts.keys())
        failed = 0
        if relevant:
            failed_stmt = (
                select(func.count(func.distinct(col(Image.id))))
                .join(StepRun, col(StepRun.image_id) == col(Image.id))
                .where(
                    *live,
                    col(StepRun.tenant_id) == tenant,
                    col(StepRun.status) == StepStatus.FAILED,
                    col(StepRun.step).in_(relevant),
                )
            )
            failed = int((await db.execute(failed_stmt)).scalar_one() or 0)
        await finalize_session(db)
    return str(coll[0] or ""), str(coll[1]), total, gen_sum, max_run_id, max_ts, failed
