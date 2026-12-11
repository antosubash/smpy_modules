"""Shared helpers for ``notify_in_worker`` contract tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from background_tasks.core import sync_db
from simple_module_core.settings.settings_hydrate import env_supplied_fields
from simple_module_db.queries.stored_settings import Setting
from sm_notifications.contracts import kinds
from sm_notifications.contracts.kinds import NotificationKind, register_kind
from sm_notifications.core import settings as st
from sm_notifications.core import worker
from sm_notifications.core.tenancy import all_tenants
from sm_notifications.models import Delivery, Notification
from sqlalchemy import select


async def no_table(_db) -> None:
    """Stub ``_override_source`` to simulate a DB without ``settings_setting``."""
    return


def reset_worker_env(monkeypatch, sf, kind: str) -> None:
    """Isolate process-global worker tenancy, env overrides, caches, kinds, and settings."""
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind(kind, kind))
    monkeypatch.setattr(worker, "worker_session_factory", lambda: sf)
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=False, default_tenant_id="default"),
    )
    monkeypatch.delenv("SM_MULTI_TENANT", raising=False)
    monkeypatch.delenv("SM_PUBLIC_BASE_URL", raising=False)
    missing_env = Path("/nonexistent/.env")
    monkeypatch.setattr("simple_module_core.settings.dotenv.find_env_file", lambda: missing_env)
    monkeypatch.setattr(
        "simple_module_hosting.config.host_settings.find_env_file", lambda: missing_env
    )
    env_supplied_fields.cache_clear()
    st.reset()


def cleanup_worker_env() -> None:
    """Clear process-global caches and installed services after each test."""
    env_supplied_fields.cache_clear()
    st.reset()


async def seed_settings(sf, *rows: Setting) -> None:
    """Create ``settings_setting`` if needed and insert ``rows``."""
    async with sf() as db:
        conn = await db.connection()
        await conn.run_sync(lambda sync_conn: Setting.__table__.create(sync_conn, checkfirst=True))
        db.add_all(rows)
        await db.commit()


async def all_notifications(sf) -> list[tuple[str, str, str | None]]:
    async with sf() as db:
        rows = (await db.execute(all_tenants(select(Notification)))).scalars().all()
        return [(r.tenant_id, r.user_id, r.link) for r in rows]


async def all_deliveries(sf) -> list[tuple[str, str, str]]:
    async with sf() as db:
        rows = (await db.execute(all_tenants(select(Delivery)))).scalars().all()
        return [(r.tenant_id, r.user_id, r.status) for r in rows]
