"""Light Celery configuration for ``simple_module_news``.

Read by ``background_tasks`` without importing ``news.tasks``. Keep this file
free of heavy imports and of Celery itself.
"""

from __future__ import annotations

TRANSLATE_DRAFT = "news.translate_draft"

QUEUE_DEFAULT = "celery"
QUEUES = {QUEUE_DEFAULT}

TASK_ROUTES = {
    TRANSLATE_DRAFT: {"queue": QUEUE_DEFAULT},
}
