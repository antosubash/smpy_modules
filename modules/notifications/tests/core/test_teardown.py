from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

import pytest
from simple_module_core.tenant_events import TenantDeleted
from simple_module_core.user_events import UserDeleted
from simple_module_db import all_tenants
from sm_notifications.core import teardown
from sm_notifications.core.tenancy import all_tenants as tagged
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.models import Delivery, Notification, Preference, UserSettings
from sm_notifications.module import NotificationsModule
from sqlalchemy import select

pytestmark = pytest.mark.unbound_tenant

GONE = uuid.UUID("0b6f3f0e-5d0a-4a8e-9a39-6a0c1f1f2b7e")
KEPT = "someone-else"
TABLES = (Notification, Delivery, Preference, UserSettings)


async def _seed(sf, tenant, user):
    with tenant_scope(tenant):
        async with sf() as db:
            note = Notification(user_id=user, kind="demo.k", title="x")
            db.add(note)
            await db.flush()
            db.add(Delivery(notification_id=note.id, user_id=user, channel="email"))
            db.add(Preference(user_id=user, kind="demo.k", channel="email", enabled=False))
            db.add(UserSettings(user_id=user, email_mode="daily"))
            await db.commit()


async def _owners(sf):
    """``(table, tenant, user)`` for every row left."""
    out = set()
    with all_tenants():
        async with sf() as db:
            for model in TABLES:
                for row in (await db.execute(tagged(select(model)))).scalars():
                    out.add((model.__name__, row.tenant_id, row.user_id))
    return out


def _everything(tenant, user):
    return {(m.__name__, tenant, user) for m in TABLES}


async def test_user_deleted_removes_that_user_everywhere(sf):
    await _seed(sf, "t1", str(GONE))
    await _seed(sf, "t2", GONE.hex)  # another spelling of the same id
    await _seed(sf, "t1", KEPT)
    removed = await teardown.on_user_deleted(UserDeleted(user_id=GONE), factory=sf)
    assert removed == 8
    assert await _owners(sf) == _everything("t1", KEPT)


async def test_tenant_deleted_removes_that_tenants_rows(sf):
    await _seed(sf, "t1", "a")
    await _seed(sf, "t1", "b")
    await _seed(sf, "t2", "a")
    event = TenantDeleted(tenant_id="t1", slug="t1", name="T1")
    assert await teardown.on_tenant_deleted(event, factory=sf) == 8
    assert await _owners(sf) == _everything("t2", "a")


async def test_an_invalid_tenant_id_deletes_nothing(sf):
    await _seed(sf, "t1", "a")
    event = TenantDeleted(tenant_id="no such/tenant", slug="x", name="x")
    assert await teardown.on_tenant_deleted(event, factory=sf) == 0
    assert await _owners(sf) == _everything("t1", "a")


async def test_deletion_is_idempotent(sf):
    await _seed(sf, "t1", str(GONE))
    event = UserDeleted(user_id=GONE)
    assert await teardown.on_user_deleted(event, factory=sf) == 4
    assert await teardown.on_user_deleted(event, factory=sf) == 0


class _Bus:
    def __init__(self) -> None:
        self.handlers: dict[type, list] = {}

    def subscribe(self, event_type, handler) -> None:
        self.handlers.setdefault(event_type, []).append(handler)


def _app(factory):
    return SimpleNamespace(state=SimpleNamespace(sm=SimpleNamespace(db=SimpleNamespace(
        session_factory=factory))))  # fmt: skip


async def test_the_module_subscribes_both_events(sf):
    bus = _Bus()
    NotificationsModule().register_event_handlers(bus, _app(sf))  # type: ignore[arg-type]
    assert set(bus.handlers) == {UserDeleted, TenantDeleted}
    await _seed(sf, "t1", str(GONE))
    (on_user,) = bus.handlers[UserDeleted]
    await on_user(UserDeleted(user_id=GONE))
    assert await _owners(sf) == set()


def test_no_app_subscribes_nothing():
    bus = _Bus()
    NotificationsModule().register_event_handlers(bus, None)  # type: ignore[arg-type]
    assert bus.handlers == {}


async def test_a_failing_cleanup_is_logged_and_swallowed(caplog):
    def broken():
        raise RuntimeError(f"db down for {GONE}")

    bus = _Bus()
    teardown.subscribe(bus, _app(broken))
    (on_user,) = bus.handlers[UserDeleted]
    with caplog.at_level(logging.WARNING):
        await on_user(UserDeleted(user_id=GONE))
    assert "RuntimeError" in caplog.text and str(GONE) not in caplog.text
