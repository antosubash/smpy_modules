"""Light Celery configuration for ``simple_module_ai``, read without importing tasks.

``ai.purge_expired_threads`` runs once a day when a host operates Celery beat,
hard-deleting idle threads older than ``AiSettings.thread_retention_days``.
Hosts without Celery workers remain unaffected. Keep this file free of heavy
imports (and of celery).
"""

from __future__ import annotations

PURGE_EXPIRED_THREADS = "ai.purge_expired_threads"

QUEUE_DEFAULT = "celery"
QUEUES = {QUEUE_DEFAULT}

TASK_ROUTES = {
    PURGE_EXPIRED_THREADS: {"queue": QUEUE_DEFAULT},
}

PURGE_INTERVAL_SECONDS = 86400.0
PURGE_EXPIRES_SECONDS = 3600

BEAT_SCHEDULE = {
    "ai-purge-expired-threads": {
        "task": PURGE_EXPIRED_THREADS,
        "schedule": PURGE_INTERVAL_SECONDS,
        "options": {"queue": QUEUE_DEFAULT, "expires": PURGE_EXPIRES_SECONDS},
    },
}
