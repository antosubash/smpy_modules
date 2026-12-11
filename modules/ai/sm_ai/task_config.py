"""Light Celery configuration for ``simple_module_ai``, read without importing tasks.

``ai.purge_expired_threads`` runs once a day when a host operates Celery beat,
hard-deleting idle threads older than ``AiSettings.thread_retention_days``.
Hosts without Celery workers remain unaffected. Queue routing is omitted so
the host's configured ``task_default_queue`` applies unless overridden by host
task routes. Keep this file free of heavy imports (and of celery).
"""

from __future__ import annotations

PURGE_EXPIRED_THREADS = "ai.purge_expired_threads"

TASK_ROUTES: dict[str, dict[str, str]] = {}

PURGE_INTERVAL_SECONDS = 86400.0
PURGE_EXPIRES_SECONDS = 3600

BEAT_SCHEDULE = {
    "ai-purge-expired-threads": {
        "task": PURGE_EXPIRED_THREADS,
        "schedule": PURGE_INTERVAL_SECONDS,
        "options": {"expires": PURGE_EXPIRES_SECONDS},
    },
}
