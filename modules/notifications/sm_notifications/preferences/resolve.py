"""Which channels and email mode apply to which recipients (one query per call)."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any, cast

from sqlalchemy import select
from sqlmodel import col

from sm_notifications.contracts.types import Channel, NotificationKind
from sm_notifications.core import constants
from sm_notifications.models import Preference, UserSettings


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
            Preference.kind == kind.key, col(Preference.user_id).in_(list(result))
        )
    )
    for user_id, channel, enabled in rows.all():
        if channel not in (constants.CHANNEL_IN_APP, constants.CHANNEL_EMAIL):
            continue
        (result[user_id].add if enabled else result[user_id].discard)(cast("Channel", channel))
    return result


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
