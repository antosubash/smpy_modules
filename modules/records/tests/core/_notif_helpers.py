"""Shared fixtures and helpers for records notification tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from simple_module_core.access.principals import PRINCIPALS_KEY
from simple_module_core.access.resources import ResourcePrincipal
from sm_records.core import _notification_runtime as notif_runtime
from sm_records.core import constants, notifications
from sm_records.core.settings import RecordsSettings
from sm_records.records.services.records import update_record
from sm_records.records.services.types import create_type
from sqlalchemy.ext.asyncio import AsyncSession

sm_notifications = pytest.importorskip("sm_notifications")
from sm_notifications.models import Base as NotificationsBase  # noqa: E402

VIEWER_PERMS = frozenset({constants.PERM_VIEW})


def make_principal(
    user_id: str,
    *,
    roles: tuple[str, ...] = ("editor",),
    permissions: frozenset[str] = VIEWER_PERMS,
) -> ResourcePrincipal:
    return ResourcePrincipal(user_id=user_id, roles=roles, permissions=permissions)


def allow_all_viewers(
    monkeypatch: pytest.MonkeyPatch,
    overrides: Mapping[str, ResourcePrincipal | None] | None = None,
) -> None:
    """Stub ``principal_for`` to grant ``records.view`` unless overridden per user."""

    async def _fake_principal(_db: Any, user_id: str, _tenant: str) -> ResourcePrincipal | None:
        if overrides is not None and user_id in overrides:
            return overrides[user_id]
        return make_principal(user_id)

    monkeypatch.setattr(notif_runtime, "principal_for", _fake_principal)


@asynccontextmanager
async def open_notif_session(
    db_state, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncSession]:
    """Single-tenant session with records + notifications tables and default viewer principals."""
    notifications.configure_app(None)
    allow_all_viewers(monkeypatch)
    async with db_state.engine.begin() as conn:
        await conn.run_sync(NotificationsBase.metadata.create_all)
        try:
            from users.models import Base as UsersBase

            await conn.run_sync(UsersBase.metadata.create_all)
        except ImportError:
            pass
    async with db_state.session_factory() as session:
        session.info[PRINCIPALS_KEY] = SimpleNamespace(multi_tenant=False)
        try:
            yield session
        finally:
            notifications.configure_app(None)


async def mk_type(
    db: AsyncSession,
    key: str,
    fields: list[dict[str, Any]],
    *,
    display_field: str | None = None,
    allowed_roles: list[str] | None = None,
    public_submissions: dict[str, Any] | None = None,
):
    return await create_type(
        db,
        key=key,
        label=key.title(),
        display_field=display_field,
        allowed_roles=allowed_roles,
        public_submissions=public_submissions,
        settings=RecordsSettings(),
        fields_raw=fields,
    )


async def upd(
    db: AsyncSession,
    rtype,
    rec,
    data: dict[str, Any],
    *,
    actor: str | None,
    status=None,
    notify: bool = True,
):
    return await update_record(
        db,
        rtype,
        rec,
        expected_version=rec.version,
        data=data,
        status=status,
        settings=RecordsSettings(),
        actor=actor,
        notify=notify,
    )
