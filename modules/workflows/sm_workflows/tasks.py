"""Celery tasks for ``simple_module_workflows`` (autodiscovered by ``background_tasks``).

Workers never build the app: both tasks open sessions from the worker's own
engine (:mod:`sm_workflows.core.worker`) and load the definitions from the
``simple_module_workflows.definitions`` entry points.
"""

from __future__ import annotations

from typing import Any

from celery import shared_task
from celery.signals import worker_process_init

from sm_workflows.core.constants import TASK_ADVANCE, TASK_SWEEP


@shared_task(name=TASK_ADVANCE)
def advance_task(run_id: str) -> str | None:
    """Advance one run (``sm_workflows.engine.advance_run``); returns the outcome
    (``None`` when eager mode runs it in the background)."""
    from sm_workflows.contracts.registry import discover_definitions
    from sm_workflows.core.worker import run_platform
    from sm_workflows.engine import advance_run

    discover_definitions()

    async def body(factory: Any) -> str:
        return (await advance_run(factory, run_id)).value

    return run_platform(body)


@shared_task(name=TASK_SWEEP)
def sweep_task() -> dict[str, int] | None:
    """Wake due runs, relaunch lost ones and fail stuck ones, tenant by tenant."""
    from dataclasses import asdict

    from sm_workflows.core.worker import run_platform
    from sm_workflows.engine.sweep import sweep

    async def body(factory: Any) -> dict[str, int]:
        return asdict(await sweep(factory))

    return run_platform(body)


@worker_process_init.connect(weak=False, dispatch_uid="sm_workflows.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine."""
    from sm_workflows.core.worker import reset_worker_runtime

    reset_worker_runtime()
