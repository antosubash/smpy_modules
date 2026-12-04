"""The framework ``ScheduledJob`` behind ``workflows.sweep``: the same sweep as
the Celery beat entry, for hosts on ``SM_IN_PROCESS_SCHEDULER`` with no beat."""

from __future__ import annotations

from dataclasses import asdict
from typing import Final

from simple_module_core.runtime.schedule import ScheduleContext, ScheduledJob

from sm_workflows.core.constants import TASK_SWEEP
from sm_workflows.task_config import SWEEP_INTERVAL_SECONDS

__all__ = ["SWEEP_JOB_TIMEOUT", "SWEEP_JOB_TTL", "sweep_job", "sweep_schedule"]

SWEEP_JOB_TTL: Final = 25.0
SWEEP_JOB_TIMEOUT: Final = 20.0


async def sweep_job(ctx: ScheduleContext) -> dict[str, int]:
    """Sweep on the app's own session factory (platform scope: no tenant bound)."""
    from sm_workflows.engine.sweep import sweep

    return asdict(await sweep(ctx.app.state.sm.db.session_factory, now=ctx.now))


def sweep_schedule() -> ScheduledJob:
    return ScheduledJob(
        name=TASK_SWEEP,
        handler=sweep_job,
        interval_seconds=SWEEP_INTERVAL_SECONDS,
        scope="platform",
        ttl=SWEEP_JOB_TTL,
        timeout=SWEEP_JOB_TIMEOUT,
        description="Wake due workflow runs, relaunch lost ones and fail stuck ones",
    )
