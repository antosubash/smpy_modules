"""Inbox writes: mark one or all of the caller's notifications read."""

from __future__ import annotations

import uuid
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import select, update
from sqlmodel import col

from sm_notifications.inbox.queries import owned
from sm_notifications.models import Notification


async def mark_read(db: Any, user_id: str, note_id: uuid.UUID) -> bool | None:
    """Mark one read: ``True`` if it changed, ``False`` if it already was read, ``None``
    when it is not the caller's (or not in this tenant)."""
    updated = await db.execute(
        update(Notification)
        .where(
            *owned(user_id), col(Notification.id) == note_id, col(Notification.read_at).is_(None)
        )
        .values(read_at=utcnow())
        .returning(col(Notification.id))
    )
    if updated.scalar_one_or_none() is not None:
        return True
    found = await db.execute(
        select(col(Notification.id)).where(*owned(user_id), col(Notification.id) == note_id)
    )
    return False if found.scalar_one_or_none() is not None else None


async def mark_all_read(db: Any, user_id: str) -> int:
    """Mark every unread notification of the caller read; returns how many changed."""
    result = await db.execute(
        update(Notification)
        .where(*owned(user_id), col(Notification.read_at).is_(None))
        .values(read_at=utcnow())
    )
    return int(result.rowcount or 0)
