"""Light Celery configuration for ``simple_module_pagebuilder``.

Read by ``background_tasks`` without importing ``pagebuilder.tasks``. Keep this
file free of heavy imports (and of celery).
"""

from __future__ import annotations

BULK_SUGGEST_ALT_TEXT = "pagebuilder.bulk_suggest_alt_text"

QUEUE_DEFAULT = "celery"
QUEUES = {QUEUE_DEFAULT}

TASK_ROUTES = {
    BULK_SUGGEST_ALT_TEXT: {"queue": QUEUE_DEFAULT},
}
