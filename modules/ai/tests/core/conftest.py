"""Shared pytest fixtures for AI core tests."""

from __future__ import annotations

import importlib

import pytest_asyncio
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from sm_ai.core import _notification_format as notif_fmt
from sm_ai.core import notifications as ai_notifications
from sm_ai.core import services
from sm_ai.core.settings import AiSettings
from sm_ai.core.tenancy import install_guard
from sm_ai.models import Base as AiBase
from sm_notifications.models import Base as NotifBase


@pytest_asyncio.fixture
async def notif_db(tmp_path, monkeypatch):
    """Isolated async SQLite DB with notifications tables and eager-kick suppressed."""
    db_path = tmp_path / "ai_notif.db"
    state = init_db(f"sqlite+aiosqlite:///{db_path}")
    attach_session_listeners(state.sync_session_class)
    install_guard(state.sync_session_class)
    async with state.engine.begin() as conn:
        await conn.run_sync(AiBase.metadata.create_all)
        await conn.run_sync(NotifBase.metadata.create_all)
    notify_mod = importlib.import_module("sm_notifications.contracts.notify")
    monkeypatch.setattr(notify_mod, "kick_after_commit", lambda _db: None)
    monkeypatch.setattr(notify_mod.live, "after_commit", lambda _db, _users: None)
    monkeypatch.delenv("SM_I18N_DEFAULT_LOCALE", raising=False)
    monkeypatch.delenv("SM_MODULES_ENABLED", raising=False)
    monkeypatch.setattr(notif_fmt, "_worker_modules_enabled", lambda: None)
    monkeypatch.setattr(notif_fmt, "_worker_default_locale", lambda: None)
    svc = services.AiServices(settings=AiSettings())
    svc.session_factory = state.session_factory
    prev = services._current
    ai_notifications.configure_app(None)
    services.install(svc)
    try:
        yield state.session_factory
    finally:
        ai_notifications.configure_app(None)
        services._current = prev
        await state.engine.dispose()
