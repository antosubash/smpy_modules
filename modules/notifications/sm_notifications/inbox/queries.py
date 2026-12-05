"""Inbox reads, always scoped to one user and one tenant."""

from __future__ import annotations

import base64
import binascii
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.models import Notification


class InvalidCursorError(ValueError):
    """The cursor is not one this API handed out."""


def encode_cursor(created_at: datetime, note_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}{constants.CURSOR_SEP}{note_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        stamp, _, ident = raw.partition(constants.CURSOR_SEP)
        at = datetime.fromisoformat(stamp)
        if at.utcoffset() is not None:  # a forged offset at the ends of the range overflows
            at = at.astimezone(UTC)  # only when bound: convert here, where it is a 422
        return at, uuid.UUID(ident)
    except (ValueError, OverflowError, binascii.Error, UnicodeError) as exc:
        raise InvalidCursorError(cursor) from exc


def serialize(note: Notification) -> dict[str, Any]:
    return {
        "id": str(note.id),
        "kind": note.kind,
        "title": note.title,
        "body": note.body,
        "link": note.link,
        "created_at": note.created_at.isoformat(),
        "read_at": note.read_at.isoformat() if note.read_at else None,
    }


def owned(user_id: str):
    """The predicates every inbox statement carries: this user, this tenant."""
    return (
        col(Notification.user_id) == user_id,
        col(Notification.tenant_id) == bound_tenant(),
    )


async def list_page(
    db: Any, user_id: str, *, unread: bool = False, cursor: str | None = None
) -> dict[str, Any]:
    """One page, newest first (keyset on ``(created_at, id)``); ``next_cursor`` is
    ``None`` on the last."""
    stmt = select(Notification).where(*owned(user_id))
    if unread:
        stmt = stmt.where(col(Notification.read_at).is_(None))
    if cursor is not None:
        at, last = decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                col(Notification.created_at) < at,
                and_(col(Notification.created_at) == at, col(Notification.id) < last),
            )
        )
    stmt = stmt.order_by(col(Notification.created_at).desc(), col(Notification.id).desc()).limit(
        constants.PAGE_SIZE + 1
    )
    rows = list((await db.execute(stmt)).scalars().all())
    more = len(rows) > constants.PAGE_SIZE
    page = rows[: constants.PAGE_SIZE]
    return {
        "items": [serialize(n) for n in page],
        "next_cursor": encode_cursor(page[-1].created_at, page[-1].id) if more else None,
    }


async def unread(db: Any, user_id: str, cap: int = constants.UNREAD_CAP) -> int:
    """The user's unread count in the bound tenant, counted up to ``cap``
    (``contracts.unread_count`` is this function)."""
    sub = (
        select(col(Notification.id))
        .where(*owned(user_id), col(Notification.read_at).is_(None))
        .limit(cap)
        .subquery()
    )
    return int((await db.execute(select(func.count()).select_from(sub))).scalar_one())
