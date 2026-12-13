"""Light Celery configuration for ``simple_module_webhooks`` (no app, no models, no celery).

* ``webhooks.deliver`` - delivers due webhook rows across every tenant; kicked
  on the commit of ``emit_event()`` and swept every minute by beat.
* ``webhooks.prune`` - daily at 03:30 UTC (defined in ``tasks.py`` because
  ``crontab`` requires celery).
"""

from __future__ import annotations

from sm_webhooks.core.constants import (
    BEAT_DELIVER,
    DELIVER_EXPIRES_SECONDS,
    DELIVER_INTERVAL_SECONDS,
    QUEUE,
    TASK_DELIVER,
    TASK_PRUNE,
)

QUEUES = {QUEUE}

TASK_ROUTES = {
    TASK_DELIVER: {"queue": QUEUE},
    TASK_PRUNE: {"queue": QUEUE},
}

BEAT_SCHEDULE = {
    BEAT_DELIVER: {
        "task": TASK_DELIVER,
        "schedule": DELIVER_INTERVAL_SECONDS,
        "options": {"queue": QUEUE, "expires": DELIVER_EXPIRES_SECONDS},
    },
}
