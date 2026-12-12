"""Optional notifications integration for Events.

All imports from ``sm_notifications.contracts`` are guarded so ``sm_events`` runs
cleanly when ``simple_module_notifications`` is not installed or not mounted.
Notification database reads and writes run inside savepoints so failures never
break event writes or registration seat admission; external delivery runs after
the caller's transaction commits.
"""

from __future__ import annotations

import logging
import weakref
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_events.content.texts import texts_of
from sm_events.core import _notification_format as fmt
from sm_events.core import constants, locales
from sm_events.core.notification_recipients import iter_eligible_follower_batches
from sm_events.core.tenancy import bound_tenant, tenant_scope
from sm_events.core.user_ids import canonical_user_id
from sm_events.models import Calendar, Event
from sm_events.models.enums import EventStatus
from sm_events.registration.availability import RegistrationEvent, ResolvedOccurrence
from sm_events.reminders import strings

__all__ = [
    "configure_app",
    "notifications_available",
    "notify_event_cancelled",
    "notify_event_changed",
    "notify_registration_confirmed",
    "register_notification_kinds",
]

logger = logging.getLogger(__name__)
_app_ref: weakref.ref[Any] | None = None


def configure_app(app: Any | None) -> None:
    """Bind the live FastAPI app (weakref) so unmounted Notifications can be detected."""
    global _app_ref
    _app_ref = weakref.ref(app) if app is not None else None


def notifications_available() -> bool:
    """True when ``simple_module_notifications`` is importable and mounted (if an app is booted)."""
    live_app = _app_ref() if _app_ref is not None else None
    if live_app is not None:
        modules = getattr(getattr(live_app.state, "sm", None), "modules", None)
        if modules is not None and not any(
            getattr(getattr(m, "meta", None), "name", None) == constants.MODULE_NOTIFICATIONS
            for m in modules
        ):
            return False
    try:
        from sm_notifications.contracts import notify as _notify  # noqa: F401
    except ImportError:
        return False
    return True


def register_notification_kinds() -> bool:
    """Register event notification kinds when ``sm_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    try:
        for key, label_key, label, digestible in constants.NOTIF_KIND_SPECS:
            register_kind(
                NotificationKind(key=key, label_key=label_key, label=label, digestible=digestible)
            )
    except Exception as exc:
        logger.warning(
            "events.notifications: failed to register notification kinds (%s)", type(exc).__name__
        )
        return False
    return True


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
    if not recipients or not notifications_available():
        return False
    from sm_notifications.contracts import notify

    clean_title, clean_body = fmt.clean(title, fmt.MAX_TITLE), fmt.clean(body, fmt.MAX_BODY)
    sent_any = False
    with tenant_scope(tenant_id):
        for offset in range(0, len(recipients), fmt.MAX_RECIPIENTS):
            batch = recipients[offset : offset + fmt.MAX_RECIPIENTS]
            try:
                async with db.begin_nested():
                    created = await notify(
                        db,
                        recipients=batch,
                        kind=kind,
                        title=clean_title,
                        body=clean_body,
                        link=link,
                        dedupe_key=dedupe_key,
                    )
                if created:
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
    title_key: str,
    changed: set[str] | frozenset[str] | None,
    original_start: datetime | None = None,
    reinstated: bool = False,
    restored: bool = False,
) -> bool:
    if event.status != EventStatus.PUBLISHED.value or not notifications_available():
        return False
    tenant_id = event.tenant_id or bound_tenant()
    key_parts = [dedupe_prefix, str(event.id), str(event.revision)]
    if original_start is not None:
        key_parts.append(original_start.isoformat())
    key = fmt.dedupe_key(*key_parts)
    sent_any = False
    try:
        with tenant_scope(tenant_id):
            async with db.begin_nested():
                cal = (
                    await db.execute(select(Calendar).where(col(Calendar.id) == event.calendar_id))
                ).scalar_one_or_none()
                texts = (await texts_of(db, [event.id]))[event.id]
            async for batch in iter_eligible_follower_batches(
                db, tenant_id=tenant_id, event_id=event.id, batch_size=fmt.MAX_RECIPIENTS
            ):
                by_locale: dict[str, list[str]] = defaultdict(list)
                for uid, raw_loc in batch:
                    by_locale[strings.catalogue_locale(raw_loc, locales.default())].append(uid)
                for lang, users in by_locale.items():
                    title, link = fmt.title_and_link(
                        event,
                        calendar=cal,
                        texts=texts,
                        locale=lang,
                        occurrence_start=original_start,
                    )
                    body = fmt.follower_body(
                        title,
                        changed=changed,
                        locale=lang,
                        original_start=original_start,
                        reinstated=reinstated,
                        restored=restored,
                    )
                    if await _send(
                        db,
                        tenant_id=tenant_id,
                        recipients=users,
                        kind=kind,
                        title=fmt.follower_title(
                            title_key,
                            title,
                            event=event,
                            locale=lang,
                            original_start=original_start,
                        ),
                        body=body,
                        link=link,
                        dedupe_key=key,
                    ):
                        sent_any = True
    except Exception as exc:
        logger.warning("events.notifications: failed to prepare %s (%s)", kind, type(exc).__name__)
        return False
    return sent_any


async def notify_registration_confirmed(
    db: AsyncSession,
    *,
    tenant_id: str,
    event: Event,
    occurrence_key: str,
    user_id: str | None,
    admission_id: str,
    occurrence: ResolvedOccurrence,
    locale: str | None = None,
    event_info: RegistrationEvent | None = None,
) -> bool:
    """Notify an authenticated user that their event registration is confirmed."""
    if not user_id or not notifications_available():
        return False
    recipient = canonical_user_id(user_id)
    lang = strings.catalogue_locale(locale, locales.default())
    try:
        with tenant_scope(tenant_id):
            notif_title, body, link = await fmt.registration_copy(
                db,
                event,
                locale=lang,
                occurrence=occurrence,
                event_info=event_info,
            )
        return await _send(
            db,
            tenant_id=tenant_id,
            recipients=[recipient],
            kind=constants.NOTIF_KIND_REGISTRATION_CONFIRMED,
            title=notif_title,
            body=body,
            link=link,
            dedupe_key=fmt.dedupe_key(
                "events:reg_confirmed", str(event.id), occurrence_key, admission_id
            ),
        )
    except Exception as exc:
        logger.warning(
            "events.notifications: failed to prepare %s (%s)",
            constants.NOTIF_KIND_REGISTRATION_CONFIRMED,
            type(exc).__name__,
        )
        return False


async def notify_event_changed(
    db: AsyncSession,
    *,
    event: Event,
    changed: set[str] | frozenset[str],
    original_start: datetime | None = None,
    reinstated: bool = False,
    restored: bool = False,
) -> bool:
    """Notify eligible followers when a published event's key details change."""
    return await _notify_followers(
        db,
        event=event,
        kind=constants.NOTIF_KIND_EVENT_CHANGED,
        dedupe_prefix="events:changed",
        title_key="changed_title",
        changed=changed,
        original_start=original_start,
        reinstated=reinstated,
        restored=restored,
    )


async def notify_event_cancelled(
    db: AsyncSession, *, event: Event, original_start: datetime | None = None
) -> bool:
    """Notify eligible followers when a published event or occurrence is cancelled."""
    return await _notify_followers(
        db,
        event=event,
        kind=constants.NOTIF_KIND_EVENT_CANCELLED,
        dedupe_prefix="events:cancelled",
        title_key="cancelled_title",
        changed=None,
        original_start=original_start,
    )


register_notification_kinds()
