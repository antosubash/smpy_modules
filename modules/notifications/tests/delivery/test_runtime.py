"""The web runtime's recipient lookup, and the headless worker app around it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from simple_module_core.access.user_directory import DirectoryUser
from sm_notifications.core.tenancy import TenancyMode
from sm_notifications.delivery import worker_app
from sm_notifications.delivery.runtime import web_runtime


class Directory:
    def __init__(self, users):
        self.users = users

    async def get_many(self, db, ids, *, with_roles=False):
        return {i: self.users[i] for i in ids if i in self.users}


USERS = {
    "ok": DirectoryUser(id="ok", email="ok@example.com", email_verified=True),
    "idp": DirectoryUser(id="idp", email="idp@example.com", email_verified=None),
    "off": DirectoryUser(id="off", email="off@example.com", is_active=False),
    "unv": DirectoryUser(id="unv", email="unv@example.com", email_verified=False),
    "blank": DirectoryUser(id="blank", email=""),
}


def _app(*, multi=False, members=None, base="https://app.example.org", locale="de"):
    state = SimpleNamespace(
        user_directory=Directory(USERS),
        sm=SimpleNamespace(
            settings=SimpleNamespace(public_base_url=base, i18n_default_locale=locale)
        ),
    )
    if multi:
        state.sm_notifications = SimpleNamespace(tenancy=TenancyMode.MULTI)
    if members is not None:

        async def check(db, tenant_id, ids):
            return [i for i in ids if i in members.get(tenant_id, ())]

        state.tenant_members = check
    return SimpleNamespace(state=state)


async def test_single_tenant_lookup():
    runtime = web_runtime(_app())
    got = await runtime.lookup(None, tenant_id="default", user_ids=[*USERS, "ghost"])
    assert got.emails == {"ok": "ok@example.com", "idp": "idp@example.com"}
    assert got.skipped == {
        "off": "inactive",
        "unv": "unverified",
        "blank": "no_email",
        "ghost": "no_user",
    }
    assert runtime.public_base_url == "https://app.example.org"
    assert runtime.locale == "de"


async def test_multi_tenant_drops_non_members():
    app = _app(multi=True, members={"t1": {"ok"}})
    got = await web_runtime(app).lookup(None, tenant_id="t1", user_ids=["ok", "idp"])
    assert got.emails == {"ok": "ok@example.com"}
    assert got.skipped == {"idp": "not_member"}


async def test_multi_tenant_without_a_membership_store_fails_closed():
    got = await web_runtime(_app(multi=True)).lookup(None, tenant_id="t1", user_ids=["ok"])
    assert got.emails == {} and got.skipped == {"ok": "not_member"}


async def test_single_mode_other_tenant_asks_the_store():
    got = await web_runtime(_app(members={})).lookup(None, tenant_id="t2", user_ids=["ok"])
    assert got.skipped == {"ok": "not_member"}


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def headless(monkeypatch):
    from fastapi import FastAPI

    app = FastAPI()
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(public_base_url="https://w.example.org", i18n_default_locale="en"),
        db=SimpleNamespace(session_factory=None),
    )
    app.state.user_directory = Directory(USERS)
    built, clock = [], Clock()

    def create(settings):
        built.append(settings)
        return app

    async def no_hydrate(app, db):
        return None

    monkeypatch.setattr(worker_app, "_settings", lambda: SimpleNamespace())
    monkeypatch.setattr(worker_app, "_create_app", create)
    monkeypatch.setattr(worker_app, "_hydrate_default", no_hydrate)
    monkeypatch.setattr(worker_app, "_clock", clock)
    worker_app.reset_worker_app()
    yield SimpleNamespace(app=app, built=built, clock=clock)
    worker_app.reset_worker_app()
    from sm_notifications.core import settings

    settings.reset()


async def test_worker_runtime_built_once_and_never_installed(headless):
    from sm_notifications.core import settings
    from sm_notifications.core.settings import (
        NotificationsServices,
        NotificationsSettings,
        install,
    )

    web = install(NotificationsServices(settings=NotificationsSettings(immediate_per_hour=3)))
    first = await worker_app.worker_runtime(None)
    second = await worker_app.worker_runtime(None)
    assert first is not None and second is not None and len(headless.built) == 1
    assert isinstance(headless.app.state.sm_notifications, NotificationsServices)
    assert headless.app.state.sm_notifications is not web
    assert settings._current is web  # the process-wide instance is the web app's
    assert first.public_base_url == "https://w.example.org"
    assert first.settings is headless.app.state.sm_notifications.settings
    got = await first.lookup(None, tenant_id="default", user_ids=["ok"])
    assert got.emails == {"ok": "ok@example.com"}


async def test_worker_runtime_ttl(headless):
    await worker_app.worker_runtime(None)
    headless.clock.now += worker_app.TTL_SECONDS + 1
    await worker_app.worker_runtime(None)
    assert len(headless.built) == 2


async def test_build_failure_fails_closed(headless, monkeypatch):
    def boom(settings):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(worker_app, "_create_app", boom)
    assert await worker_app.worker_runtime(None) is None
    assert worker_app.worker_runtime_supported() is False
    headless.clock.now += worker_app.RETRY_SECONDS + 1
    monkeypatch.setattr(worker_app, "_create_app", lambda s: headless.app)
    assert await worker_app.worker_runtime(None) is not None


async def test_no_secret_key_builds_nothing(headless, monkeypatch):
    def refuse():
        raise worker_app.NoSecretKey

    monkeypatch.setattr(worker_app, "_settings", refuse)
    assert await worker_app.worker_runtime(None) is None
    assert headless.built == []


async def test_a_live_app_is_used_instead_of_a_headless_one(headless):
    from sm_notifications.core.settings import register_live_app

    live = _app(base="https://live.example.org")
    register_live_app(live)
    runtime = await worker_app.delivery_runtime(None)
    assert runtime is not None and runtime.public_base_url == "https://live.example.org"
    assert headless.built == []


async def test_without_a_live_app_the_headless_one_is_built(headless):
    runtime = await worker_app.delivery_runtime(None)
    assert runtime is not None and len(headless.built) == 1


async def test_worker_syncs_settings_and_origin_without_rebuild(headless, monkeypatch):
    from sm_notifications.core.settings import NotificationsSettings

    origins = ["https://tick1.example.org", "https://tick2.example.org", ""]
    tick = 0

    async def fake_hydrate(app, db):
        nonlocal tick
        tick += 1
        app.state.sm_notifications.settings = NotificationsSettings(immediate_per_hour=5 + tick)
        app.state.sm.settings.public_base_url = origins[tick - 1]

    monkeypatch.setattr(worker_app, "_hydrate_default", fake_hydrate)
    first = await worker_app.worker_runtime(None)
    assert first is not None and first.public_base_url == "https://tick1.example.org"
    second = await worker_app.worker_runtime(None)
    assert second is not None
    assert len(headless.built) == 1
    assert second.settings.immediate_per_hour == 7
    assert second.public_base_url == "https://tick2.example.org"
    third = await worker_app.worker_runtime(None)
    assert third is not None
    assert len(headless.built) == 1
    assert third.public_base_url == ""
