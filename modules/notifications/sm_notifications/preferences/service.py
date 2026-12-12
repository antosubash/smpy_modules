"""Read and write one user's notification preferences."""

from __future__ import annotations

import uuid
from typing import Any

from simple_module_db import mark_written
from sqlalchemy.dialects import postgresql, sqlite

from sm_notifications.contracts.kinds import all_kinds
from sm_notifications.contracts.types import NotificationKind
from sm_notifications.core import constants
from sm_notifications.core.settings import current_settings
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.models import Preference, UserSettings
from sm_notifications.preferences.resolve import channels_for_user, email_modes


def _module_of(kind: NotificationKind) -> str:
    return kind.key.split(constants.KIND_MODULE_SEP, 1)[0]


async def read(db: Any, user_id: str) -> dict[str, Any]:
    """The user's email mode and, per registered kind, which channels are on.

    Email shows as off for a kind whose in-app channel is off: ``notify()`` writes
    nothing for such a kind, so no email can go out for it either.
    """
    modes = await email_modes(db, [user_id])
    registered = all_kinds()
    by_kind = await channels_for_user(db, user_id, registered)
    kinds: list[dict[str, Any]] = []
    for kind in registered:
        on = by_kind[kind.key]
        if constants.CHANNEL_IN_APP not in on:
            on.discard(constants.CHANNEL_EMAIL)
        kinds.append(
            {
                "key": kind.key,
                "label_key": kind.label_key,
                "label": kind.label,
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
    """Store ``email_mode`` and every (kind, channel) choice for ``user_id`` via upserts.

    ``choices`` has been checked against the registry by the caller. A kind with
    ``in_app`` off is stored with ``email`` off too (see :func:`read`).
    """
    tenant = bound_tenant()
    dialect = postgresql if db.sync_session.get_bind().dialect.name == "postgresql" else sqlite
    us_table = UserSettings.__table__
    await db.execute(
        dialect.insert(us_table)
        .values(id=uuid.uuid4(), tenant_id=tenant, user_id=user_id, email_mode=email_mode)
        .on_conflict_do_update(
            index_elements=[us_table.c.tenant_id, us_table.c.user_id],
            set_={"email_mode": email_mode},
        )
    )
    rows: list[dict[str, Any]] = []
    for kind, channels in choices.items():
        if not channels.get(constants.CHANNEL_IN_APP, True):
            channels = {**channels, constants.CHANNEL_EMAIL: False}
        for channel, enabled in channels.items():
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant,
                    "user_id": user_id,
                    "kind": kind,
                    "channel": channel,
                    "enabled": enabled,
                }
            )
    if rows:
        pref_table = Preference.__table__
        stmt = dialect.insert(pref_table).values(rows)
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[
                    pref_table.c.tenant_id,
                    pref_table.c.user_id,
                    pref_table.c.kind,
                    pref_table.c.channel,
                ],
                set_={"enabled": stmt.excluded.enabled},
            )
        )
    mark_written(db)  # Core DML: the ORM never sees it
    await db.flush()


async def disable_email(db: Any, user_id: str, kind: str | None = None) -> None:
    """Turn email off for ``user_id``: one ``kind`` or all kinds when ``kind`` is ``None``/``*``.

    Upserts only the targeted setting (``UserSettings.email_mode = "off"`` for all kinds,
    or ``Preference(channel="email", enabled=False)`` for one kind) without touching
    ``in_app`` or unrelated kinds. Idempotent.
    """
    tenant = bound_tenant()
    dialect = postgresql if db.sync_session.get_bind().dialect.name == "postgresql" else sqlite
    if kind is None or kind == constants.UNSUBSCRIBE_SCOPE_ALL:
        us_table = UserSettings.__table__
        await db.execute(
            dialect.insert(us_table)
            .values(
                id=uuid.uuid4(),
                tenant_id=tenant,
                user_id=user_id,
                email_mode=constants.EMAIL_MODE_OFF,
            )
            .on_conflict_do_update(
                index_elements=[us_table.c.tenant_id, us_table.c.user_id],
                set_={"email_mode": constants.EMAIL_MODE_OFF},
            )
        )
    else:
        pref_table = Preference.__table__
        await db.execute(
            dialect.insert(pref_table)
            .values(
                id=uuid.uuid4(),
                tenant_id=tenant,
                user_id=user_id,
                kind=kind,
                channel=constants.CHANNEL_EMAIL,
                enabled=False,
            )
            .on_conflict_do_update(
                index_elements=[
                    pref_table.c.tenant_id,
                    pref_table.c.user_id,
                    pref_table.c.kind,
                    pref_table.c.channel,
                ],
                set_={"enabled": False},
            )
        )
    mark_written(db)  # Core DML: the ORM never sees it
    await db.flush()
