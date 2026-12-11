"""The daily digest: one email per user listing the rows waiting in ``digest``.

Beat runs :func:`digest_due` hourly; :func:`run_digest` handles one tenant. A user's rows
wait in ``digest`` because their email mode is ``daily`` or because the hourly cap moved
them there. Each run:

0. with ``email_enabled`` off (the admin kill switch) marks every waiting row **skipped**
   (``email_disabled``) and sends nothing, as the deliver pass does: re-enabling email
   never releases a backlog;
1. marks the rows of a user whose mode is now ``off`` **skipped** (``email_off``), and at
   send time those of a kind whose email or in-app channel the user has since turned off;
2. picks the users who are *due*. The day is cut into windows starting at
   ``digest_hour_utc:00``; a user is due when their last digest is before the current
   window's start and either the hour is ``digest_hour_utc`` or a row has waited
   ``DIGEST_AGE_HOURS`` (a missed hour, or capped rows of an ``immediate`` user, never wait
   more than a day). So a user gets at most one digest per window, and an off-hour
   catch-up never moves the next digest off the digest hour;
3. with a console sender marks their rows **skipped** (``no_transport``), and a recipient
   the runtime refuses gets its rows skipped with the runtime's reason;
4. *claims* each remaining user by moving ``last_digest_at`` to now, compare-and-set on the
   value it read (a new settings row when there is none), and commits the claim before
   sending: a concurrent run loses the claim and sends nothing;
5. sends one email with the newest ``DIGEST_MAX_ITEMS`` and "and N more", then marks every
   row it read ``sent`` with ``via_digest`` (the immediate cap ignores those). A failed send
   leaves the rows in ``digest`` and puts ``last_digest_at`` back, so the next hourly run
   tries again.

A worker killed between the send and the commit leaves the rows in ``digest`` behind a claimed
window: they go out again the next day, at most once more. Logs carry the tenant and the
exception class, never an address.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

from simple_module_core.mailer.mail import resolve_mail_sender
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import no_tenant
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from sm_notifications.core import constants, tenancy
from sm_notifications.core.sweep import tenants_where
from sm_notifications.delivery import send
from sm_notifications.delivery.message import render_digest
from sm_notifications.delivery.runtime import DeliveryRuntime, RuntimeFor
from sm_notifications.models import Delivery, Notification, UserSettings
from sm_notifications.preferences.resolve import email_refused

__all__ = ["digest_due", "run_digest"]

logger = logging.getLogger(__name__)

_wall = utcnow
"""The ``sent_at`` stamp of a digest's rows; tests replace it."""


def _waiting() -> tuple[Any, ...]:
    return (
        col(Delivery.channel) == constants.CHANNEL_EMAIL,
        col(Delivery.status) == constants.STATUS_DIGEST,
    )


async def _skip(db: Any, users: Collection[str], code: str) -> None:
    if users:
        await db.execute(
            update(Delivery)
            .where(*_waiting(), col(Delivery.user_id).in_(sorted(users)))
            .values(status=constants.STATUS_SKIPPED, error_code=code)
            .execution_options(synchronize_session=False)
        )


async def _candidates(db: Any) -> dict[str, tuple[datetime, str, datetime | None]]:
    """``user -> (oldest waiting row, email mode, last_digest_at)`` for every user with rows."""
    oldest = await db.execute(
        select(col(Delivery.user_id), func.min(col(Notification.created_at)))
        .join(Notification, col(Notification.id) == col(Delivery.notification_id))
        .where(*_waiting())
        .group_by(col(Delivery.user_id))
    )
    found = dict(oldest.tuples().all())
    if not found:
        return {}
    stored = await db.execute(
        select(UserSettings).where(col(UserSettings.user_id).in_(sorted(found)))
    )
    known = {s.user_id: (s.email_mode, s.last_digest_at) for s in stored.scalars().all()}
    return {
        user: (first, *known.get(user, (constants.EMAIL_MODE_IMMEDIATE, None)))
        for user, first in found.items()
    }


def _window_start(now: datetime, hour: int) -> datetime:
    """The most recent ``hour:00`` at or before ``now``."""
    start = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return start if start <= now else start - timedelta(days=1)


def _is_due(first: datetime, last: datetime | None, now: datetime, hour: int) -> bool:
    if last is not None and last >= _window_start(now, hour):
        return False
    return now.hour == hour or now - first >= timedelta(hours=constants.DIGEST_AGE_HOURS)


async def _claim(db: Any, user: str, now: datetime, last: datetime | None) -> bool:
    """Move the user's ``last_digest_at`` from ``last`` to ``now``; ``False`` when another run
    already did (a lost compare-and-set, or a settings row it inserted first)."""
    if last is None:
        exists = await db.execute(
            select(col(UserSettings.id)).where(col(UserSettings.user_id) == user)
        )
        if exists.first() is None:
            try:
                async with db.begin_nested():
                    db.add(UserSettings(user_id=user, last_digest_at=now))
                return True
            except IntegrityError:
                return False
    where = col(UserSettings.last_digest_at)
    result = await db.execute(
        update(UserSettings)
        .where(
            col(UserSettings.user_id) == user,
            where.is_(None) if last is None else where == last,
        )
        .values(last_digest_at=now)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


async def _unclaim(db: Any, user: str, last: datetime | None) -> None:
    await db.execute(
        update(UserSettings)
        .where(col(UserSettings.user_id) == user)
        .values(last_digest_at=last)
        .execution_options(synchronize_session=False)
    )


async def _send_digest(
    db: Any, sender: Any, runtime: DeliveryRuntime, user: str, address: str,
    last: datetime | None,
) -> bool:  # fmt: skip
    rows = await db.execute(
        select(col(Delivery.id), Notification)
        .join(Notification, col(Notification.id) == col(Delivery.notification_id))
        .where(*_waiting(), col(Delivery.user_id) == user)
        .order_by(col(Notification.created_at).desc(), col(Notification.id))
    )
    found = rows.tuples().all()
    # A kind whose email (or in-app) the user has turned off since the row was queued
    # never goes out, as in the immediate path.
    refused = await email_refused(db, {(user, note.kind) for _, note in found})
    if refused:
        dropped = [i for i, note in found if (user, note.kind) in refused]
        await db.execute(
            update(Delivery)
            .where(*_waiting(), col(Delivery.id).in_(dropped))
            .values(status=constants.STATUS_SKIPPED, error_code=constants.ERR_EMAIL_OFF)
            .execution_options(synchronize_session=False)
        )
        found = [(i, note) for i, note in found if (user, note.kind) not in refused]
    if not found:
        await _unclaim(db, user, last)
        await db.commit()
        return False
    shown = [note for _, note in found[: constants.DIGEST_MAX_ITEMS]]
    more = len(found) - len(shown)
    try:
        message = render_digest(
            shown, runtime.public_base_url, runtime.locale, to=address, more=more
        )
    except Exception as exc:  # a bad address or a rendering bug: this user only
        code: str | None = type(exc).__name__
    else:
        code = await send._transport(sender, message)
    if code is not None:
        logger.warning("notifications: digest %s tenant=%s", code, tenancy.bound_tenant())
        await _unclaim(db, user, last)
        await db.commit()
        return False
    await db.execute(
        update(Delivery)
        .where(*_waiting(), col(Delivery.id).in_([i for i, _ in found]))
        .values(status=constants.STATUS_SENT, sent_at=_wall(), error_code=None, via_digest=True)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return True


async def run_digest(runtime: DeliveryRuntime, db: Any, now: datetime) -> int:
    """Send the due digests of the bound tenant; the number of emails sent."""
    candidates = await _candidates(db)
    if not runtime.settings.email_enabled:
        await _skip(db, candidates, constants.ERR_EMAIL_DISABLED)
        await db.commit()
        return 0
    off = {u for u, (_, mode, _) in candidates.items() if mode == constants.EMAIL_MODE_OFF}
    await _skip(db, off, constants.ERR_EMAIL_OFF)
    hour = runtime.settings.digest_hour_utc
    due = {
        user: last
        for user, (first, mode, last) in candidates.items()
        if user not in off and _is_due(first, last, now, hour)
    }
    if not due:
        await db.commit()
        return 0
    sender = await resolve_mail_sender(db)
    if not getattr(sender, "delivers_email", False):
        await _skip(db, due, constants.ERR_NO_TRANSPORT)
        await db.commit()
        return 0
    found = await runtime.lookup(db, tenant_id=tenancy.bound_tenant(), user_ids=due)
    for user in sorted(set(due) - set(found.emails)):
        await _skip(db, [user], found.skipped.get(user, constants.ERR_NO_USER))
    await db.commit()
    sent = 0
    for user, address in sorted(found.emails.items()):
        if not await _claim(db, user, now, due[user]):
            await db.rollback()
            continue
        await db.commit()
        try:
            sent += int(await _send_digest(db, sender, runtime, user, address, due[user]))
        except Exception as exc:  # the class only: a message can quote an address
            await db.rollback()
            await _unclaim(db, user, due[user])
            await db.commit()
            logger.warning(
                "notifications: digest failed tenant=%s (%s)",
                tenancy.bound_tenant(),
                type(exc).__name__,
            )
    return sent


async def digest_due(factory: Any, *, runtime_for: RuntimeFor, now: datetime | None = None) -> int:
    """Run :func:`run_digest` in every tenant with waiting rows; the emails sent."""
    now = now or _wall()
    sent = 0
    with no_tenant():
        for tenant in await tenants_where(factory, col(Delivery.tenant_id), *_waiting()):
            if not tenancy.valid_tenant(tenant):
                logger.warning("notifications: digest skips rows with invalid tenant %r", tenant)
                continue
            with tenancy.tenant_scope(tenant):
                async with factory() as db:
                    runtime = await runtime_for(db)
                    if runtime is None:
                        return sent
                    try:
                        sent += await run_digest(runtime, db, now)
                    except Exception as exc:  # the class only: a message can quote an address
                        logger.warning(
                            "notifications: digest failed for tenant %r (%s)",
                            tenant,
                            type(exc).__name__,
                        )
    return sent
