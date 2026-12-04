"""Hand a run's next advance to a worker once the caller's transaction commits."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Final, Protocol

from sm_workflows.core.constants import QUEUE, TASK_ADVANCE

__all__ = [
    "COUNTDOWN_MAX",
    "LocalDispatch",
    "countdown_until",
    "schedule_advance",
    "set_local_dispatch",
]

COUNTDOWN_MAX: Final = timedelta(hours=1)
"""Longer waits get no countdown message: Redis would redeliver it once its
visibility timeout passed. The sweep wakes them instead."""


type LocalDispatch = Callable[[str, str, float | None], None]
"""``(run_id, tenant_id, countdown)``: where advances go instead of Celery."""

_local: LocalDispatch | None = None


def set_local_dispatch(target: LocalDispatch | None) -> LocalDispatch | None:
    """Send every advance to ``target`` instead of Celery (``None`` restores
    Celery); returns the previous target.

    For :class:`sm_workflows.testing.WorkflowTestRunner`, which advances runs
    inline. The target is called at once, not after commit: an advance for a
    rolled-back run finds no run and does nothing.
    """
    global _local
    previous, _local = _local, target
    return previous


class RunRef(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def tenant_id(self) -> str: ...


def countdown_until(wake_at: datetime, now: datetime) -> float | None:
    """Seconds from ``now`` to ``wake_at`` when that is short enough to send as
    a Celery countdown, else ``None`` (left to the sweep)."""
    delta = wake_at - now
    if delta > COUNTDOWN_MAX:
        return None
    return max(0.0, delta.total_seconds())


def schedule_advance(db: Any, run: RunRef, *, countdown: float | None = None) -> None:
    """Send ``workflows.advance(run.id)`` on the ``workflows`` queue, stamped
    with the run's tenant, after ``db`` commits (never if it rolls back).

    The task is named, not imported, so this stays usable before (and without)
    the worker's task module; once registered, Celery routes through it (and
    runs it inline in eager mode).
    """
    if _local is not None:
        _local(run.id, run.tenant_id, countdown)
        return
    from background_tasks import enqueue_after_commit
    from background_tasks.executions.tenant_context import TENANT_HEADER
    from celery import signature

    options: dict[str, Any] = {"queue": QUEUE, "headers": {TENANT_HEADER: run.tenant_id}}
    if countdown is not None:
        options["countdown"] = countdown
    enqueue_after_commit(db, signature(TASK_ADVANCE, options=options), run.id)
