"""Optional ``simple_module_notifications`` adopter for Images processing.

Soft-optional: imports from ``sm_notifications.contracts`` only inside helpers
so Images boots, runs its pipeline, and finishes jobs normally when
``simple_module_notifications`` is absent or fails at runtime.

Kinds register at import time (never in ``on_startup``) so both the web process
and Celery workers know them.
"""

from __future__ import annotations

import logging
import uuid
from typing import Final

from sm_images.core import constants

logger = logging.getLogger(__name__)

KIND_PROCESSING_FINISHED: Final = "images.processing_finished"
KIND_PROCESSING_FAILED: Final = "images.processing_failed"
LABEL_KEY_PROCESSING_FINISHED: Final = "images.notifications.processing_finished"
LABEL_KEY_PROCESSING_FAILED: Final = "images.notifications.processing_failed"
LABEL_PROCESSING_FINISHED: Final = "Image processing finished"
LABEL_PROCESSING_FAILED: Final = "Image processing failed"

_TITLE_MAX: Final = 200
_BODY_MAX: Final = 2000
_DEDUPE_MAX: Final = 128


def register_notification_kinds() -> None:
    """Register Images notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return
    for key, label_key, label in (
        (KIND_PROCESSING_FINISHED, LABEL_KEY_PROCESSING_FINISHED, LABEL_PROCESSING_FINISHED),
        (KIND_PROCESSING_FAILED, LABEL_KEY_PROCESSING_FAILED, LABEL_PROCESSING_FAILED),
    ):
        register_kind(NotificationKind(key=key, label_key=label_key, label=label))


register_notification_kinds()


def collection_link(collection_id: uuid.UUID) -> str:
    return f"{constants.VIEW_PREFIX}/{collection_id}"


def plural(count: int, singular: str, plural_word: str) -> str:
    return f"{count} {singular if count == 1 else plural_word}"


def _clamp(text: str, limit: int) -> str:
    return text.replace("\x00", "").strip()[:limit]


async def _notify_in_worker(
    *,
    tenant_id: str,
    recipients: list[str],
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> list[uuid.UUID]:
    try:
        from sm_notifications.contracts import notify_in_worker
    except ImportError:
        return []
    return await notify_in_worker(
        tenant_id=tenant_id,
        recipients=recipients,
        kind=kind,
        title=title,
        body=body,
        link=link,
        dedupe_key=dedupe_key,
    )


async def send_safe(
    *,
    tenant_id: str,
    recipient: str | None,
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> None:
    user_id = (recipient or "").strip()
    if not user_id or not tenant_id:
        return
    try:
        await _notify_in_worker(
            tenant_id=tenant_id,
            recipients=[user_id],
            kind=kind,
            title=_clamp(title, _TITLE_MAX),
            body=_clamp(body, _BODY_MAX),
            link=link,
            dedupe_key=dedupe_key[:_DEDUPE_MAX],
        )
    except Exception:
        logger.warning(
            "images.notifications.send_failed kind=%s dedupe_key=%s",
            kind,
            dedupe_key,
            exc_info=True,
        )


from sm_images.core.notifications.hooks import (  # noqa: E402
    notify_import_terminal,
    notify_regroup_terminal,
    schedule_collection_processed_notification,
)

__all__ = [
    "KIND_PROCESSING_FAILED",
    "KIND_PROCESSING_FINISHED",
    "LABEL_KEY_PROCESSING_FAILED",
    "LABEL_KEY_PROCESSING_FINISHED",
    "collection_link",
    "notify_import_terminal",
    "notify_regroup_terminal",
    "plural",
    "register_notification_kinds",
    "schedule_collection_processed_notification",
    "send_safe",
]
