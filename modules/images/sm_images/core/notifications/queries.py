"""Database queries for Images notification hooks."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Final

from simple_module_db import finalize_session
from sqlalchemy import String, case, cast, func, select, text
from sqlmodel import col

from sm_images.ingest.imports.jobs import CLAIMABLE
from sm_images.models import Collection, Image, ImportJob, Prompt, StepRun
from sm_images.models.enums import JobStatus, PromptScope, StepStatus
from sm_images.pipeline import registry
from sm_images.pipeline.advance import collection_config
from sm_images.pipeline.runtime import Runtime, first_row

__all__ = ["BLOCKING_IMPORTS", "BatchState", "collect_batch_state", "fetch_one"]

logger = logging.getLogger(__name__)

BLOCKING_IMPORTS: Final = (*CLAIMABLE, JobStatus.PAUSED)
"""Import statuses that defer collection-level processing notifications."""


@dataclass(frozen=True)
class BatchState:
    name: str
    owner_id: str
    total: int
    gen_sum: int
    all_gen_sum: int
    max_img_ts: int
    max_img_id: str
    max_run_id: int
    max_run_ts: int
    failed: int


async def fetch_one(runtime: Runtime, stmt: Any, label: str, job_id: uuid.UUID) -> Any | None:
    try:
        return await first_row(runtime, stmt)
    except Exception:
        logger.warning("images.notifications.%s_lookup_failed job=%s", label, job_id, exc_info=True)
        return None


def _ts_us(dt: Any) -> int:
    return int(dt.timestamp() * 1_000_000) if dt is not None else 0


async def collect_batch_state(
    runtime: Runtime, tenant: str, collection_id: uuid.UUID
) -> BatchState | None:
    """Return batch state once settled; uses REPEATABLE READ on PostgreSQL."""
    in_coll = (
        col(Image.collection_id) == collection_id,
        col(Image.tenant_id) == tenant,
    )
    live = (*in_coll, col(Image.is_deleted).is_(False))
    async with runtime.session_factory() as db:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        # Fast indexed check first so unfinished collections stay O(1).
        unprocessed = select(col(Image.id)).where(
            *live, col(Image.processed_generation) < col(Image.processing_generation)
        )
        if (await db.execute(unprocessed.limit(1))).first() is not None:
            await finalize_session(db)
            return None
        active_import = select(col(ImportJob.id)).where(
            col(ImportJob.collection_id) == collection_id,
            col(ImportJob.tenant_id) == tenant,
            col(ImportJob.status).in_(BLOCKING_IMPORTS),
        )
        if (await db.execute(active_import.limit(1))).first() is not None:
            await finalize_session(db)
            return None
        agg = (
            await db.execute(
                select(
                    func.count(case((col(Image.is_deleted).is_(False), 1))),
                    func.coalesce(
                        func.sum(
                            case(
                                (
                                    col(Image.is_deleted).is_(False),
                                    col(Image.processed_generation),
                                ),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(func.sum(col(Image.processed_generation)), 0),
                    func.max(case((col(Image.is_deleted).is_(False), col(Image.created_at)))),
                    func.max(case((col(Image.is_deleted).is_(False), cast(col(Image.id), String)))),
                )
                .where(*in_coll)
                .execution_options(include_deleted=True)
            )
        ).one()
        total = int(agg[0] or 0)
        if total <= 0:
            await finalize_session(db)
            return None
        gen_sum, all_gen_sum = int(agg[1] or 0), int(agg[2] or 0)
        max_img_ts, max_img_id = _ts_us(agg[3]), str(agg[4] or "")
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
        max_run_id, max_run_ts = int(run_agg[0] or 0), _ts_us(run_agg[1])
        cfg = await collection_config(db, tenant, collection_id)
        auto_run_ids = (
            (
                await db.execute(
                    select(col(Prompt.id)).where(
                        col(Prompt.collection_id) == collection_id,
                        col(Prompt.tenant_id) == tenant,
                        col(Prompt.scope) == PromptScope.IMAGE,
                        col(Prompt.auto_run).is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        relevant = set(cfg.enabled()) | {f"{registry.PROMPT_PREFIX}{pid}" for pid in auto_run_ids}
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
    return BatchState(
        name=str(coll[0] or ""),
        owner_id=str(coll[1]),
        total=total,
        gen_sum=gen_sum,
        all_gen_sum=all_gen_sum,
        max_img_ts=max_img_ts,
        max_img_id=max_img_id,
        max_run_id=max_run_id,
        max_run_ts=max_run_ts,
        failed=failed,
    )
