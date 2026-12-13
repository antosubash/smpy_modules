"""Shared pytest fixtures for ``simple_module_webhooks``."""

from __future__ import annotations

import pytest
from sm_webhooks.core import crypto, tenancy
from sm_webhooks.core.settings import WebhooksServices, WebhooksSettings, install

from tests.pg_support import arm_reset, make_db_state


@pytest.fixture(autouse=True)
def _default_crypto_and_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SM_SECRET_KEY", "test-webhooks-secret-key-0123456789")
    monkeypatch.delenv("SM_SECRET_KEY_PREVIOUS", raising=False)
    monkeypatch.setattr(crypto, "_secret_provider", lambda: "test-webhooks-secret-key-0123456789")
    crypto._dotenv_previous.cache_clear()
    crypto._dotenv_secret.cache_clear()
    install(WebhooksServices(settings=WebhooksSettings()))
    yield
    crypto._dotenv_previous.cache_clear()
    crypto._dotenv_secret.cache_clear()


@pytest.fixture(autouse=True)
def _arm_database_reset():
    arm_reset()
    yield


@pytest.fixture(autouse=True)
def _bind_default_tenant(request: pytest.FixtureRequest):
    if request.node.get_closest_marker("unbound_tenant"):
        yield
        return
    with tenancy.tenant_scope(tenancy.DEFAULT_TENANT):
        yield


@pytest.fixture
async def db_state():
    state = await make_db_state()
    tenancy.install_guard(state.sync_session_class)
    try:
        yield state
    finally:
        await state.engine.dispose()


@pytest.fixture
async def db(db_state):
    async with db_state.session_factory() as session:
        yield session
