"""Read and write one user's notification preferences."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlmodel import col

from sm_notifications.contracts.kinds import all_kinds
from sm_notifications.contracts.types import NotificationKind
from sm_notifications.core import constants
from sm_notifications.core.settings import current_settings
from sm_notifications.models import Preference, UserSettings
from sm_notifications.preferences.resolve import channels_for, email_modes


def _module_of(kind: NotificationKind) -> str:
    return kind.key.split(constants.KIND_MODULE_SEP, 1)[0]


async def read(db: Any, user_id: str) -> dict[str, Any]:
    """The user's email mode and, per registered kind, which channels are on."""
    modes = await email_modes(db, [user_id])
    kinds: list[dict[str, Any]] = []
    for kind in all_kinds():
        on = (await channels_for(db, [user_id], kind))[user_id]
        kinds.append(
            {
                "key": kind.key,
                "label_key": kind.label_key,
                "module": _module_of(kind),
                "channels": {ch: ch in on for ch in constants.CHANNELS},
            }
        )
    return {
        "email_mode": modes[user_id],
        "email_available": current_settings().email_enabled,
        "kinds": kinds,
    }


async def write(
    db: Any, user_id: str, email_mode: str, choices: dict[str, dict[str, bool]]
) -> None:
    """Store ``email_mode`` and every (kind, channel) choice for ``user_id``.

    ``choices`` has been checked against the registry by the caller.
    """
    settings_row = (
        await db.execute(select(UserSettings).where(col(UserSettings.user_id) == user_id))
    ).scalar_one_or_none()
    if settings_row is None:
        db.add(UserSettings(user_id=user_id, email_mode=email_mode))
    else:
        settings_row.email_mode = email_mode
    existing = {
        (p.kind, p.channel): p
        for p in (await db.execute(select(Preference).where(col(Preference.user_id) == user_id)))
        .scalars()
        .all()
    }
    for kind, channels in choices.items():
        for channel, enabled in channels.items():
            row = existing.get((kind, channel))
            if row is None:
                db.add(Preference(user_id=user_id, kind=kind, channel=channel, enabled=enabled))
            else:
                row.enabled = enabled
    await db.flush()
