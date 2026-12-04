"""Light Celery configuration for ``simple_module_search``."""

from __future__ import annotations

DRAIN_OUTBOX = "search.drain_outbox"
REINDEX_SOURCE = "search.reindex_source"

QUEUE_DEFAULT = "search"
QUEUES = {QUEUE_DEFAULT}

TASK_ROUTES = {
    DRAIN_OUTBOX: {"queue": QUEUE_DEFAULT},
    REINDEX_SOURCE: {"queue": QUEUE_DEFAULT},
}

DRAIN_INTERVAL_SECONDS = 30.0
DRAIN_EXPIRES_SECONDS = 25

BEAT_SCHEDULE = {
    "search-drain-outbox": {
        "task": DRAIN_OUTBOX,
        "schedule": DRAIN_INTERVAL_SECONDS,
        "options": {"queue": QUEUE_DEFAULT, "expires": DRAIN_EXPIRES_SECONDS},
    },
}
