"""Optional ``simple_module_notifications`` adopter for Images processing.

Soft-optional: imports from ``sm_notifications.contracts`` only inside helpers
so Images boots, runs its pipeline, and finishes jobs normally when
``simple_module_notifications`` is absent, unmounted, or fails at runtime.

Kinds register at import time (never in ``on_startup``) so both the web process
and Celery workers know them.
"""

from __future__ import annotations

from sm_images.core.notifications.hooks import (
    notify_collection_processed,
    notify_import_terminal,
    notify_regroup_terminal,
    schedule_collection_processed_notification,
)
from sm_images.core.notifications.runtime import (
    KIND_PROCESSING_FAILED,
    KIND_PROCESSING_FINISHED,
    LABEL_KEY_PROCESSING_FAILED,
    LABEL_KEY_PROCESSING_FINISHED,
    collection_link,
    configure_app,
    notifications_available,
    register_notification_kinds,
    send_safe,
)

register_notification_kinds()

__all__ = [
    "KIND_PROCESSING_FAILED",
    "KIND_PROCESSING_FINISHED",
    "LABEL_KEY_PROCESSING_FAILED",
    "LABEL_KEY_PROCESSING_FINISHED",
    "collection_link",
    "configure_app",
    "notifications_available",
    "notify_collection_processed",
    "notify_import_terminal",
    "notify_regroup_terminal",
    "register_notification_kinds",
    "schedule_collection_processed_notification",
    "send_safe",
]
