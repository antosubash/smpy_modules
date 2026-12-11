"""Celery tasks for newsletter (autodiscovered by ``background_tasks``).

Imported by every process that builds the Celery app - the web process and
every worker, including the test runner's eager app - so it stays light:
Celery here, everything else inside the bodies. Routing, queues and beat are
in :mod:`sm_newsletter.task_config`.

* ``newsletter.reconcile_suppressions()`` - the hourly beat: every tenant's
  list opt-outs re-read from records into the suppression store
  (:mod:`sm_newsletter.core.suppression.reconcile`).
* ``newsletter.dispatch()`` - the beat every minute: one dispatcher tick
  (:mod:`sm_newsletter.sending.runtime`), refused as ``not_configured`` while
  the worker has no secret key or no readable SMTP password.
* ``newsletter.run_import(tenant_id, import_id)`` - one slice of a Mailchimp import,
  enqueued again until it is done (:mod:`sm_newsletter.imports.runner`).
* ``newsletter.import_janitor()`` - the hourly beat: expires unapplied imports and
  relaunches lost ones (:mod:`sm_newsletter.imports.janitor`).

Bodies run through :mod:`sm_newsletter.core.worker`: no app, a fresh event
loop per task, and each body binds every tenant itself.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from celery import shared_task
from celery.signals import worker_process_init

from sm_newsletter.task_config import DISPATCH, IMPORT_JANITOR, RECONCILE_SUPPRESSIONS, RUN_IMPORT

logger = logging.getLogger(__name__)


def _in_running_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@shared_task(name=RECONCILE_SUPPRESSIONS)
def reconcile_suppressions() -> dict[str, int] | None:
    """One reconcile pass; returns (and logs) its summary (``None`` in background eager mode)."""
    from sm_newsletter.core.clock import utcnow
    from sm_newsletter.core.suppression.reconcile import reconcile_async
    from sm_newsletter.core.worker import run_platform

    now = utcnow()

    async def body(factory: Any) -> dict[str, int]:
        summary = await reconcile_async(factory, now=now)
        logger.info(
            "newsletter.reconcile_suppressions: %d list(s), %d new suppression(s), %d failed",
            summary["lists"],
            summary["suppressed"],
            summary["failed"],
        )
        return summary

    return run_platform(body)


@shared_task(name=DISPATCH)
def dispatch() -> dict[str, Any] | None:
    """One dispatcher tick; returns (and logs) its summary (``None`` in background eager mode)."""
    from dataclasses import asdict

    from sm_newsletter.core.worker import run_platform
    from sm_newsletter.sending.runtime import dispatch_async

    async def body(factory: Any) -> dict[str, Any]:
        summary = asdict(await dispatch_async(factory))
        logger.info(
            "newsletter.dispatch: %d started, %d spent, %d skipped, %d paused, %d finished (%s)",
            summary["started"],
            summary["spent"],
            summary["skipped"],
            summary["paused"],
            summary["finished"],
            summary["stopped"],
        )
        return summary

    return run_platform(body)


@shared_task(name=RUN_IMPORT)
def run_import(tenant_id: str, import_id: int) -> str | None:
    """One slice of an import. ``more`` (the slice already released its lease, D2)
    sends the next one; a failure is recorded on the job and the result is the fixed
    string ``"failed"``, never an exception that could carry an address (D6).
    In background eager mode (called from a running loop) the detached thread
    iterates slices to a terminal state."""
    from sm_newsletter.core.errors_import import ImportFailed
    from sm_newsletter.core.worker import run_platform
    from sm_newsletter.imports.launch import enqueue
    from sm_newsletter.imports.runner import run_import_async

    detached = _in_running_loop()

    async def body(factory: Any) -> str:
        try:
            while True:
                slice_result = await run_import_async(
                    factory,
                    tenant_id=tenant_id,
                    import_id=import_id,
                    app=None,  # a worker: records reads its settings with settings_for (#336)
                )
                if not detached or slice_result != "more":
                    return slice_result
        except ImportFailed:
            return "failed"

    result = run_platform(body)
    if result == "more":
        enqueue(tenant_id, import_id)
    return result


@shared_task(name=IMPORT_JANITOR)
def import_janitor() -> dict[str, int] | None:
    """One janitor pass; returns (and logs) its counts (``None`` in background eager mode)."""
    from celery import current_app

    from sm_newsletter.core.clock import utcnow
    from sm_newsletter.core.worker import run_platform
    from sm_newsletter.imports.janitor import janitor_async

    now = utcnow()
    # Celery stores current_app in thread-local state, not contextvars, so bind the
    # caller's app on the detached thread before janitor_async calls enqueue().
    celery_app = current_app._get_current_object()  # pyright: ignore[reportAttributeAccessIssue]
    detached = _in_running_loop()

    async def body(factory: Any) -> dict[str, int]:
        if detached:
            celery_app.set_current()
        summary = await janitor_async(factory, now=now)
        logger.info(
            "newsletter.import_janitor: %d expired, %d relaunched, %d failed",
            summary["expired"],
            summary["relaunched"],
            summary["failed"],
        )
        return summary

    return run_platform(body)


@worker_process_init.connect(weak=False, dispatch_uid="sm_newsletter.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine."""
    from sm_newsletter.core.worker import reset_worker_runtime

    reset_worker_runtime()
