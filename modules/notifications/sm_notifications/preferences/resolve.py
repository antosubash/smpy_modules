"""Which channels and email mode apply to which recipients (one query per call)."""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import select
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.models import Preference, UserSettings

if TYPE_CHECKING:  # importing contracts at runtime would cycle back through notify()
    from sm_notifications.contracts.types import Channel, NotificationKind


def _apply_channel_rows(result: dict[str, set[Channel]], rows: Any) -> dict[str, set[Channel]]:
    for key, channel, enabled in rows:
        if channel not in constants.CHANNELS:
            continue
        (result[key].add if enabled else result[key].discard)(cast("Channel", channel))
    return result


async def channels_for(
    db: Any, user_ids: Collection[str], kind: NotificationKind
) -> dict[str, set[Channel]]:
    """Per user, the channels ``kind`` is delivered on: the kind's defaults
    adjusted by the user's stored per-channel choices."""
    result: dict[str, set[Channel]] = {uid: set(kind.default_channels) for uid in user_ids}
    if not result:
        return result
    rows = await db.execute(
        select(col(Preference.user_id), col(Preference.channel), col(Preference.enabled)).where(
            col(Preference.kind) == kind.key, col(Preference.user_id).in_(list(result))
        )
    )
    return _apply_channel_rows(result, rows.all())


async def channels_for_user(
    db: Any, user_id: str, kinds: Collection[NotificationKind]
) -> dict[str, set[Channel]]:
    """Per registered kind, the channels ``user_id`` receives, in a single query."""
    result: dict[str, set[Channel]] = {kind.key: set(kind.default_channels) for kind in kinds}
    if not result:
        return result
    rows = await db.execute(
        select(col(Preference.kind), col(Preference.channel), col(Preference.enabled)).where(
            col(Preference.user_id) == user_id, col(Preference.kind).in_(list(result))
        )
    )
    return _apply_channel_rows(result, rows.all())


async def email_modes(db: Any, user_ids: Collection[str]) -> dict[str, str]:
    """Per user, ``immediate`` / ``daily`` / ``off`` (``immediate`` without a row)."""
    modes = dict.fromkeys(user_ids, constants.EMAIL_MODE_IMMEDIATE)
    if not modes:
        return modes
    rows = await db.execute(
        select(col(UserSettings.user_id), col(UserSettings.email_mode)).where(
            col(UserSettings.user_id).in_(list(modes))
        )
    )
    for user_id, mode in rows.all():
        modes[user_id] = mode
    return modes


async def email_refused(db: Any, pairs: Collection[tuple[str, str]]) -> set[tuple[str, str]]:
    """The ``(user, kind)`` pairs whose email the user has turned off since the row was
    written: email mode ``off``, or the kind's ``email`` or ``in_app`` channel off."""
    users = {user for user, _ in pairs}
    if not users:
        return set()
    off = {
        u for u, mode in (await email_modes(db, users)).items() if mode == constants.EMAIL_MODE_OFF
    }
    rows = await db.execute(
        select(col(Preference.user_id), col(Preference.kind)).where(
            col(Preference.user_id).in_(sorted(users)),
            col(Preference.kind).in_(sorted({kind for _, kind in pairs})),
            col(Preference.channel).in_((constants.CHANNEL_IN_APP, constants.CHANNEL_EMAIL)),
            col(Preference.enabled).is_(False),
        )
    )
    refused = {(user, kind) for user, kind in rows.all()}
    return {(user, kind) for user, kind in pairs if user in off or (user, kind) in refused}


async def push_refused(db: Any, pairs: Collection[tuple[str, str]]) -> set[tuple[str, str]]:
    """The ``(user, kind)`` pairs whose push the user has turned off since the row was
    written: the kind's ``push`` or ``in_app`` channel off."""
    users = {user for user, _ in pairs}
    if not users:
        return set()
    rows = await db.execute(
        select(col(Preference.user_id), col(Preference.kind)).where(
            col(Preference.user_id).in_(sorted(users)),
            col(Preference.kind).in_(sorted({kind for _, kind in pairs})),
            col(Preference.channel).in_((constants.CHANNEL_IN_APP, constants.CHANNEL_PUSH)),
            col(Preference.enabled).is_(False),
        )
    )
    refused = {(user, kind) for user, kind in rows.all()}
    return {(user, kind) for user, kind in pairs if (user, kind) in refused}
