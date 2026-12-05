"""Light Celery configuration for ``simple_module_notifications`` (no app, no models, no celery).

* ``notifications.deliver`` - sends the due email rows of every tenant; kicked on the commit
  of a ``notify()`` and swept every minute by beat. A queued sweep expires after 55 s: the
  next one finds the same rows.
* ``notifications.digest`` - hourly: the daily digest emails, each at the hour the
  settings name.
* ``notifications.prune`` - daily at 03:00 UTC. Its beat entry is in ``tasks.py``, because a
  time of day needs celery's ``crontab`` and this file stays free of celery.
"""

from __future__ import annotations

from sm_notifications.core.constants import (
    BEAT_DELIVER,
    BEAT_DIGEST,
    DELIVER_EXPIRES_SECONDS,
    DELIVER_INTERVAL_SECONDS,
    DIGEST_EXPIRES_SECONDS,
    DIGEST_INTERVAL_SECONDS,
    QUEUE,
    TASK_DELIVER,
    TASK_DIGEST,
    TASK_PRUNE,
)

QUEUES = {QUEUE}

TASK_ROUTES = {
    TASK_DELIVER: {"queue": QUEUE},
    TASK_DIGEST: {"queue": QUEUE},
    TASK_PRUNE: {"queue": QUEUE},
}

BEAT_SCHEDULE = {
    BEAT_DELIVER: {
        "task": TASK_DELIVER,
        "schedule": DELIVER_INTERVAL_SECONDS,
        "options": {"queue": QUEUE, "expires": DELIVER_EXPIRES_SECONDS},
    },
    BEAT_DIGEST: {
        "task": TASK_DIGEST,
        "schedule": DIGEST_INTERVAL_SECONDS,
        "options": {"queue": QUEUE, "expires": DIGEST_EXPIRES_SECONDS},
    },
}
