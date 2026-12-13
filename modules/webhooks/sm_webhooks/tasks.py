"""Celery tasks for ``simple_module_webhooks`` (autodiscovered by ``background_tasks``).

Workers never build the web app: every task opens sessions from the worker's own
engine (:mod:`sm_webhooks.core.worker`), resolves the encryption secret via
:mod:`sm_webhooks.core.secret`, and enumerates tenants itself.
"""

from __future__ import annotations

from typing import Any

from celery import shared_task
from celery.schedules import crontab
from celery.signals import worker_process_init

from sm_webhooks.core.constants import (
    BEAT_PRUNE,
    PRUNE_EXPIRES_SECONDS,
    PRUNE_HOUR_UTC,
    PRUNE_MINUTE_UTC,
    QUEUE,
    TASK_DELIVER,
    TASK_PRUNE,
)

BEAT_SCHEDULE = {
    BEAT_PRUNE: {
        "task": TASK_PRUNE,
        "schedule": crontab(minute=PRUNE_MINUTE_UTC, hour=PRUNE_HOUR_UTC),
        "options": {"queue": QUEUE, "expires": PRUNE_EXPIRES_SECONDS},
    },
}


@shared_task(name=TASK_DELIVER)
def deliver_task() -> dict[str, int] | None:
    """Deliver due webhook rows across every tenant."""
    from dataclasses import asdict

    from sm_webhooks.core.secret import install, resolve_worker_secret
    from sm_webhooks.core.worker import run_platform
    from sm_webhooks.delivery import tick

    install(resolve_worker_secret())

    async def body(factory: Any) -> dict[str, int]:
        return asdict(await tick.deliver_due(factory))

    return run_platform(body)


@shared_task(name=TASK_PRUNE)
def prune_task() -> dict[str, int] | None:
    """Delete webhook delivery rows older than ``retention_days``."""
    from sm_webhooks.core import retention
    from sm_webhooks.core.worker import run_platform

    async def body(factory: Any) -> dict[str, int]:
        return {"deleted": await retention.prune_due(factory)}

    return run_platform(body)


@worker_process_init.connect(weak=False, dispatch_uid="sm_webhooks.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine."""
    from sm_webhooks.core.worker import reset_worker_runtime

    reset_worker_runtime()
