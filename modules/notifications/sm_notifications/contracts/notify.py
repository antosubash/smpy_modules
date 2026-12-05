"""``notify()``: write inbox and delivery rows in the caller's transaction."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlmodel import col

from sm_notifications import live
from sm_notifications.contracts import _observers
from sm_notifications.contracts.kinds import get_kind
from sm_notifications.core import constants
from sm_notifications.core.links import check_link, origin_of
from sm_notifications.core.settings import current_settings
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.delivery.kick import kick_after_commit
from sm_notifications.models import Delivery, Notification
from sm_notifications.preferences.resolve import channels_for, email_modes

__all__ = ["notify", "unread_count"]


def _app_settings(db: Any) -> Any:
    return current_settings(db.info.get("app") if hasattr(db, "info") else None)


def _validate(recipients: Sequence[str], title: str, body: str | None, link: str | None, db: Any):
    if len(recipients) > constants.MAX_RECIPIENTS:
        raise ValueError(f"at most {constants.MAX_RECIPIENTS} recipients per call")
    if not title or len(title) > constants.TITLE_LEN:
        raise ValueError(f"title must be 1-{constants.TITLE_LEN} characters")
    if body is not None and len(body) > constants.BODY_LEN:
        raise ValueError(f"body must be at most {constants.BODY_LEN} characters")
    if link is not None:
        check_link(link, origin_of(db))


async def _already_notified(db: Any, tenant: str, users: list[str], key: str) -> set[str]:
    rows = await db.execute(
        select(col(Notification.user_id)).where(
            col(Notification.tenant_id) == tenant,
            col(Notification.dedupe_key) == key,
            col(Notification.user_id).in_(users),
        )
    )
    return set(rows.scalars().all())


async def notify(
    db: Any,
    *,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
) -> list[uuid.UUID]:
    """Notify ``recipients`` (user ids) in ``db``'s transaction; never commits.

    Returns the ids of the notifications created. A recipient who already has
    one with ``dedupe_key`` is skipped; a recipient whose ``in_app`` preference
    for the kind is off gets nothing. Email rows follow the recipient's mode.
    """
    tenant = bound_tenant()
    spec = get_kind(kind)
    _validate(recipients, title, body, link, db)
    users = list(dict.fromkeys(recipients))
    if dedupe_key is not None and users:
        users = [
            u for u in users if u not in await _already_notified(db, tenant, users, dedupe_key)
        ]
    channels = await channels_for(db, users, spec)
    modes = await email_modes(db, users)
    email_on = _app_settings(db).email_enabled
    created: list[uuid.UUID] = []
    notified: list[str] = []
    deliveries: list[Delivery] = []
    for user in users:
        if constants.CHANNEL_IN_APP not in channels[user]:
            continue
        note = Notification(
            user_id=user, kind=kind, title=title, body=body, link=link, dedupe_key=dedupe_key
        )
        db.add(note)
        created.append(note.id)
        notified.append(user)
        mode = modes[user]
        if (
            email_on
            and constants.CHANNEL_EMAIL in channels[user]
            and mode != constants.EMAIL_MODE_OFF
        ):
            digest = mode == constants.EMAIL_MODE_DAILY and spec.digestible
            deliveries.append(
                Delivery(
                    notification_id=note.id,
                    user_id=user,
                    channel=constants.CHANNEL_EMAIL,
                    status=constants.STATUS_DIGEST if digest else constants.STATUS_PENDING,
                )
            )
    if not created:
        return []
    await db.flush()  # notifications first: deliveries reference them
    if deliveries:
        db.add_all(deliveries)
        await db.flush()
    for user in notified:
        for observer in _observers.observers:
            observer(user, kind, title, body, link)
    if deliveries:
        kick_after_commit(db)
    live.after_commit(db, notified)
    return created


async def unread_count(db: Any, user_id: str, cap: int = constants.UNREAD_CAP) -> int:
    """The user's unread notifications, counted up to ``cap``."""
    sub = (
        select(col(Notification.id))
        .where(col(Notification.user_id) == user_id, col(Notification.read_at).is_(None))
        .limit(cap)
        .subquery()
    )
    return int((await db.execute(select(func.count()).select_from(sub))).scalar_one())
