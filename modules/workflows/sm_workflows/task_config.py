"""Light Celery configuration for ``simple_module_workflows`` (no app, no models)."""

from __future__ import annotations

from sm_workflows.core.constants import QUEUE, TASK_ADVANCE, TASK_SWEEP

QUEUES = {QUEUE}

TASK_ROUTES = {
    TASK_ADVANCE: {"queue": QUEUE},
    TASK_SWEEP: {"queue": QUEUE},
}

SWEEP_INTERVAL_SECONDS = 30.0
SWEEP_EXPIRES_SECONDS = 25

BEAT_SCHEDULE = {
    "workflows-sweep": {
        "task": TASK_SWEEP,
        "schedule": SWEEP_INTERVAL_SECONDS,
        "options": {"queue": QUEUE, "expires": SWEEP_EXPIRES_SECONDS},
    },
}
