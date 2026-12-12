"""Optional notifications integration for assigned records.

Registers the ``records.assigned_changed`` notification kind at import time
(never in ``on_startup``, so Celery workers know the kind without booting the
web app) and notifies assigned users when another actor updates a record.

Recipient resolution:
1. Explicit assignment fields in ``record.data`` (``assignee_id``,
   ``assigned_to``, ``owner_id`` — a single non-whitespace user id or a
   sequence of them).
2. Otherwise, the record's creator/owner (``record.created_by``).

Self-updates (``recipient == actor``, compared in canonical UUID form when
applicable) are always skipped. Every notification write runs inside a
protective savepoint and degrades to a no-op when
``simple_module_notifications`` is absent or unavailable.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Final
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core import constants
from sm_records.models import Record, RecordType

__all__ = [
    "assigned_recipients",
    "notify_assigned_record_changed",
    "record_link",
    "register_notification_kinds",
]

logger = logging.getLogger(__name__)

_MAX_USER_ID_LEN: Final = 255
_MAX_TITLE_LEN: Final = 200
_MAX_BODY_LEN: Final = 2000


def register_notification_kinds() -> bool:
    """Register records notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    register_kind(
        NotificationKind(
            key=constants.NOTIFICATION_KIND_ASSIGNED_CHANGED,
            label_key=constants.NOTIFICATION_LABEL_KEY_ASSIGNED_CHANGED,
            label=constants.NOTIFICATION_LABEL_ASSIGNED_CHANGED,
        )
    )
    return True


def _canonical_user(user_id: str) -> str:
    """Normalize UUID-shaped ids to lowercase hyphenated form; leave other ids intact."""
    try:
        return str(uuid.UUID(user_id))
    except ValueError:
        return user_id


def _valid_user_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if not value or len(value) > _MAX_USER_ID_LEN:
        return None
    if "\0" in value or any(ch.isspace() for ch in value):
        return None
    return _canonical_user(value)


def _extract_field_users(value: object) -> list[str]:
    single = _valid_user_id(value)
    if single is not None:
        return [single]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            user_id = _valid_user_id(item)
            if user_id is not None:
                out.append(user_id)
        return out
    return []


def assigned_recipients(record: Record, *, exclude_actor: str | None = None) -> list[str]:
    """Return deduplicated assigned user ids for ``record``, excluding ``exclude_actor``."""
    data: dict[str, Any] = record.data or {}
    found: list[str] = []
    for key in constants.NOTIFICATION_ASSIGNEE_FIELDS:
        if key in data:
            found.extend(_extract_field_users(data[key]))
    if not found:
        owner = _valid_user_id(getattr(record, "created_by", None))
        if owner is not None:
            found.append(owner)
    actor_canonical = _valid_user_id(exclude_actor)
    deduped = list(dict.fromkeys(found))
    if actor_canonical is not None:
        deduped = [u for u in deduped if u != actor_canonical]
    return deduped


def record_link(rtype: RecordType, record: Record) -> str:
    """Relative console link to edit ``record``."""
    return f"{constants.VIEW_PREFIX}/{quote(rtype.key, safe='')}/{quote(record.uuid, safe='')}"


def _clean_text(text: str, limit: int) -> str:
    cleaned = text.replace("\0", "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 1]}…"


def _dedupe_key(rtype: RecordType, record: Record) -> str:
    type_part = str(rtype.id) if rtype.id is not None else rtype.key[:32]
    return f"records:changed:{type_part}:{record.uuid}:v{record.version}"


async def notify_assigned_record_changed(
    db: AsyncSession,
    rtype: RecordType,
    record: Record,
    *,
    actor: str | None = None,
    status_before: str | None = None,
) -> list[uuid.UUID]:
    """Notify assigned user(s) when another actor updates ``record``.

    Runs inside a protective savepoint so a missing notifications table or
    transient failure never breaks the record update.
    """
    recipients = assigned_recipients(record, exclude_actor=actor)
    if not recipients:
        return []
    try:
        from sm_notifications.contracts import notify
    except ImportError:
        return []

    label = (record.display_title or "").strip() or record.uuid
    title = _clean_text(f"{rtype.label} updated: {label}", _MAX_TITLE_LEN)
    status_after = record.status.value
    if status_before and status_before != status_after:
        raw_body = (
            f"Status changed from {status_before} to {status_after} (version {record.version})."
        )
    else:
        raw_body = f"Version {record.version} was saved."
    body = _clean_text(raw_body, _MAX_BODY_LEN)

    try:
        async with db.begin_nested():
            return await notify(
                db,
                recipients=recipients,
                kind=constants.NOTIFICATION_KIND_ASSIGNED_CHANGED,
                title=title,
                body=body,
                link=record_link(rtype, record),
                dedupe_key=_dedupe_key(rtype, record),
            )
    except Exception as exc:
        logger.warning(
            "records.notifications: failed to notify for %s/%s (%s)",
            rtype.key,
            record.uuid,
            exc,
        )
        return []


register_notification_kinds()
