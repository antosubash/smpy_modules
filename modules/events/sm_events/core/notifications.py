"""Optional notifications integration for Events.

All imports from ``sm_notifications.contracts`` are guarded so ``sm_events`` runs
cleanly when ``simple_module_notifications`` is not installed or not mounted.
Notification failures are logged and swallowed inside a savepoint so they never
break event writes or registration seat admission.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_events.content.public_read import pick_text
from sm_events.core import constants, locales
from sm_events.core.tenancy import bound_tenant, tenant_scope
from sm_events.models import Calendar, Event, EventFollow, EventText, Visibility
from sm_events.models.enums import EventStatus
from sm_events.reminders import formatting
from sm_events.web.endpoints.public import _urls

__all__ = [
    "notify_event_cancelled",
    "notify_event_changed",
    "notify_registration_confirmed",
    "register_notification_kinds",
]

logger = logging.getLogger(__name__)

_MAX_RECIPIENTS: Final = 500
_MAX_TITLE: Final = 200
_MAX_BODY: Final = 2000
_MAX_DEDUPE_KEY: Final = 128

_CHANGE_LABELS: Final[tuple[tuple[frozenset[str], str], ...]] = (
    (frozenset({"times", "rrule"}), "schedule"),
    (frozenset({"venue_name", "address", "online_url", "attendance_mode"}), "location"),
    (frozenset({"texts"}), "details"),
)


def _clean(text: str, limit: int) -> str:
    return text.replace("\0", "")[:limit]


def _dedupe_key(*parts: str) -> str:
    raw = ":".join(parts)
    if len(raw) <= _MAX_DEDUPE_KEY:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"{raw[: _MAX_DEDUPE_KEY - len(digest) - 1]}:{digest}"


def _format_changed_body(
    title: str, changed: set[str] | frozenset[str], *, original_start: datetime | None
) -> str:
    if original_start is not None:
        return f"An occurrence of {title} was rescheduled."
    parts = [label for keys, label in _CHANGE_LABELS if changed & keys]
    if not parts:
        return f"{title} was updated."
    summary = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" and {parts[-1]}"
    return f"{title} was updated ({summary})."


def register_notification_kinds() -> bool:
    """Register event notification kinds when ``sm_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    for key, label_key, label, digestible in constants.NOTIF_KIND_SPECS:
        register_kind(
            NotificationKind(key=key, label_key=label_key, label=label, digestible=digestible)
        )
    return True


async def _follower_user_ids(
    db: AsyncSession, *, tenant_id: str, event_id: uuid.UUID
) -> list[str]:
    stmt = (
        select(col(EventFollow.user_id))
        .where(col(EventFollow.tenant_id) == tenant_id, col(EventFollow.event_id) == event_id)
        .distinct()
        .order_by(col(EventFollow.user_id).asc())
    )
    return [uid for uid in (await db.execute(stmt)).scalars().all() if uid]


async def _event_title_and_link(
    db: AsyncSession, event: Event, *, occurrence_start: datetime | None = None
) -> tuple[str, str]:
    cal = (
        await db.execute(select(Calendar).where(col(Calendar.id) == event.calendar_id))
    ).scalar_one_or_none()
    text_rows = (
        await db.execute(select(EventText).where(col(EventText.event_id) == event.id))
    ).scalars().all()
    texts = {row.locale: row for row in text_rows}
    chosen: EventText | None = None
    if texts:
        served = {name: row for name, row in texts.items() if name in locales.supported()}
        chosen = pick_text(served or texts, locales.default(), locales.default())
    title = (chosen.title.strip() if chosen is not None and chosen.title else "") or "Event"
    if (
        cal is not None
        and cal.visibility == Visibility.PUBLIC.value
        and chosen is not None
        and chosen.slug
    ):
        day = (
            occurrence_start.astimezone(formatting.zone_of(event.timezone)).date()
            if occurrence_start is not None and event.rrule
            else None
        )
        return title, _urls.event_path(chosen.slug, chosen.locale, day)
    return title, f"{constants.EDITOR_URL}/{event.id}"


async def _send(
    db: AsyncSession,
    *,
    tenant_id: str,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> bool:
    unique = [r for r in dict.fromkeys(recipients) if r]
    if not unique:
        return False
    try:
        from sm_notifications.contracts import notify
    except ImportError:
        return False
    clean_title, clean_body = _clean(title, _MAX_TITLE), _clean(body, _MAX_BODY)
    sent_any = False
    with tenant_scope(tenant_id):
        for offset in range(0, len(unique), _MAX_RECIPIENTS):
            batch = unique[offset : offset + _MAX_RECIPIENTS]
            try:
                async with db.begin_nested():
                    await notify(
                        db,
                        recipients=batch,
                        kind=kind,
                        title=clean_title,
                        body=clean_body,
                        link=link,
                        dedupe_key=dedupe_key,
                    )
                sent_any = True
            except Exception as exc:
                logger.warning(
                    "events.notifications: failed to send %s (%s)", kind, type(exc).__name__
                )
    return sent_any


async def _notify_followers(
    db: AsyncSession,
    *,
    event: Event,
    kind: str,
    dedupe_prefix: str,
    title_prefix: str,
    changed: set[str] | frozenset[str] | None,
    original_start: datetime | None = None,
) -> bool:
    if event.status != EventStatus.PUBLISHED.value:
        return False
    tenant_id = event.tenant_id or bound_tenant()
    with tenant_scope(tenant_id):
        recipients = await _follower_user_ids(db, tenant_id=tenant_id, event_id=event.id)
        if not recipients:
            return False
        title, link = await _event_title_and_link(db, event, occurrence_start=original_start)
    if changed is not None:
        body = _format_changed_body(title, changed, original_start=original_start)
    elif original_start is not None:
        body = f"An occurrence of {title} has been cancelled."
    else:
        body = f"{title} has been cancelled."
    key_parts = [dedupe_prefix, str(event.id), str(event.revision)]
    if original_start is not None:
        key_parts.append(original_start.isoformat())
    return await _send(
        db,
        tenant_id=tenant_id,
        recipients=recipients,
        kind=kind,
        title=f"{title_prefix}: {title}",
        body=body,
        link=link,
        dedupe_key=_dedupe_key(*key_parts),
    )


async def notify_registration_confirmed(
    db: AsyncSession,
    *,
    tenant_id: str,
    event: Event,
    occurrence_key: str,
    holder: str,
    user_id: str | None,
    title: str | None = None,
    page_path: str | None = None,
    when_text: str | None = None,
) -> bool:
    """Notify an authenticated user that their event registration is confirmed."""
    if not user_id or not user_id.strip():
        return False
    if title and page_path:
        resolved_title, resolved_link = title, page_path
    else:
        with tenant_scope(tenant_id):
            resolved_title, resolved_link = await _event_title_and_link(db, event)
        resolved_title, resolved_link = title or resolved_title, page_path or resolved_link
    body = (
        f"Your registration for {resolved_title} ({when_text}) is confirmed."
        if when_text
        else f"Your registration for {resolved_title} is confirmed."
    )
    return await _send(
        db,
        tenant_id=tenant_id,
        recipients=[user_id.strip()],
        kind=constants.NOTIF_KIND_REGISTRATION_CONFIRMED,
        title=f"Registration confirmed: {resolved_title}",
        body=body,
        link=resolved_link,
        dedupe_key=_dedupe_key("events:reg_confirmed", str(event.id), occurrence_key, holder),
    )


async def notify_event_changed(
    db: AsyncSession,
    *,
    event: Event,
    changed: set[str] | frozenset[str],
    original_start: datetime | None = None,
) -> bool:
    """Notify followers when a published event's key details change."""
    return await _notify_followers(
        db,
        event=event,
        kind=constants.NOTIF_KIND_EVENT_CHANGED,
        dedupe_prefix="events:changed",
        title_prefix="Event updated",
        changed=changed,
        original_start=original_start,
    )


async def notify_event_cancelled(
    db: AsyncSession, *, event: Event, original_start: datetime | None = None
) -> bool:
    """Notify followers when a published event or occurrence is cancelled."""
    return await _notify_followers(
        db,
        event=event,
        kind=constants.NOTIF_KIND_EVENT_CANCELLED,
        dedupe_prefix="events:cancelled",
        title_prefix="Event cancelled",
        changed=None,
        original_start=original_start,
    )


register_notification_kinds()
