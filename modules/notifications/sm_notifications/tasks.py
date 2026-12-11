"""Celery tasks for ``simple_module_notifications`` (autodiscovered by ``background_tasks``).

Workers never build the web app: every task opens sessions from the worker's own
engine (:mod:`sm_notifications.core.worker`) and enumerates tenants itself. The
deliver task resolves addresses through the headless app of
:mod:`sm_notifications.delivery.worker_app`.
"""

from __future__ import annotations

from typing import Any

from celery import shared_task
from celery.schedules import crontab
from celery.signals import worker_process_init

from sm_notifications.core.constants import (
    BEAT_DIGEST,
    BEAT_PRUNE,
    DIGEST_EXPIRES_SECONDS,
    PRUNE_EXPIRES_SECONDS,
    PRUNE_HOUR_UTC,
    QUEUE,
    TASK_DELIVER,
    TASK_DIGEST,
    TASK_PRUNE,
)

# The entries that need a time of day live here (``crontab``); the others are in
# ``task_config.BEAT_SCHEDULE``, which is read without importing this file.
BEAT_SCHEDULE = {
    BEAT_DIGEST: {  # at the top of the hour, so a digest goes out at its hour, not later
        "task": TASK_DIGEST,
        "schedule": crontab(minute=0),
        "options": {"queue": QUEUE, "expires": DIGEST_EXPIRES_SECONDS},
    },
    BEAT_PRUNE: {
        "task": TASK_PRUNE,
        "schedule": crontab(minute=0, hour=PRUNE_HOUR_UTC),
        "options": {"queue": QUEUE, "expires": PRUNE_EXPIRES_SECONDS},
    },
}


@shared_task(name=TASK_DELIVER)
def deliver_task() -> dict[str, int] | None:
    """Send the due email rows of every tenant (``None`` when eager mode runs it in the
    background)."""
    from dataclasses import asdict

    from sm_notifications.core.worker import run_platform
    from sm_notifications.delivery import tick
    from sm_notifications.delivery.worker_app import delivery_runtime

    async def body(factory: Any) -> dict[str, int]:
        return asdict(await tick.deliver_due(factory, runtime_for=delivery_runtime))

    return run_platform(body)


@shared_task(name=TASK_DIGEST)
def digest_task() -> dict[str, int] | None:
    """The daily digest emails of every tenant (each user at ``digest_hour_utc``)."""
    from sm_notifications.core.worker import run_platform
    from sm_notifications.delivery import digest
    from sm_notifications.delivery.worker_app import delivery_runtime

    async def body(factory: Any) -> dict[str, int]:
        return {"sent": await digest.digest_due(factory, runtime_for=delivery_runtime)}

    return run_platform(body)


@shared_task(name=TASK_PRUNE)
def prune_task() -> dict[str, int] | None:
    """Delete every tenant's notifications past ``retention_days``."""
    from sm_notifications.core import retention
    from sm_notifications.core.worker import run_platform
    from sm_notifications.delivery.worker_app import delivery_runtime

    async def body(factory: Any) -> dict[str, int]:
        return {"deleted": await retention.prune_due(factory, runtime_for=delivery_runtime)}

    return run_platform(body)


@worker_process_init.connect(weak=False, dispatch_uid="sm_notifications.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine or headless app."""
    from sm_notifications.core.worker import reset_worker_runtime
    from sm_notifications.delivery.worker_app import reset_worker_app

    reset_worker_runtime()
    reset_worker_app()
