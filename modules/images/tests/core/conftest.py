"""Shared fixtures and helpers for Images notification tests."""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest_asyncio
from background_tasks.core import sync_db
from simple_module_core.settings.settings_hydrate import env_supplied_fields
from sm_images.core.notifications import register_notification_kinds
from sm_images.models import Collection
from sm_notifications.core import settings as notif_settings
from sm_notifications.core import worker as notif_worker
from sm_notifications.core.tenancy import all_tenants as notif_all_tenants
from sm_notifications.models import Base as NotificationsBase
from sm_notifications.models import Notification
from sqlalchemy import select

DEFAULT_STEPS = {"exif": {"enabled": True}, "renditions": {"enabled": True}}


@pytest_asyncio.fixture
async def notif_pipe(pipe, monkeypatch, captured_tasks):
    """Create notifications tables on ``pipe``'s DB and route ``notify_in_worker`` there."""
    async with pipe.db_state.engine.begin() as conn:
        await conn.run_sync(NotificationsBase.metadata.create_all)
    monkeypatch.setattr(
        notif_worker, "worker_session_factory", lambda: pipe.db_state.session_factory
    )
    monkeypatch.setattr(sync_db, "async_database_url", lambda: str(pipe.db_state.engine.url))
    monkeypatch.delenv("SM_I18N_DEFAULT_LOCALE", raising=False)
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=False, default_tenant_id="default"),
    )
    missing_env = Path("/nonexistent/.env")
    monkeypatch.setattr("simple_module_core.settings.dotenv.find_env_file", lambda: missing_env)
    monkeypatch.setattr(
        "simple_module_hosting.config.host_settings.find_env_file", lambda: missing_env
    )
    env_supplied_fields.cache_clear()
    notif_settings.reset()
    register_notification_kinds()
    yield pipe
    env_supplied_fields.cache_clear()
    notif_settings.reset()


async def make_collection(
    pipe, *, owner_id: str, name: str, steps: dict | None = None
) -> Collection:
    async with pipe.db_state.session_factory() as db:
        row = Collection(
            slug=f"c-{uuid.uuid4().hex[:8]}",
            name=name,
            owner_id=owner_id,
            pipeline_config={"steps": steps if steps is not None else DEFAULT_STEPS},
        )
        db.add(row)
        await db.commit()
        return row


async def all_notifs(pipe) -> list[Notification]:
    async with pipe.db_state.session_factory() as db:
        rows = (await db.execute(notif_all_tenants(select(Notification)))).scalars().all()
        return list(rows)
