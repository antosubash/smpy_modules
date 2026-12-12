"""Shared fixtures for the workflows tests.

``_default_tenant``: every workflows table carries ``MultiTenantMixin``, whose
column is ``NOT NULL`` and stamped from the bound tenant at flush, so a test
that inserts a row needs one bound.

``_arm_database_reset``: on Postgres it is what makes the *first* database a
test asks for a clean one (see :func:`tests.pg_support.arm_reset`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from simple_module_core.runtime.leases import InProcessLeaseBackend, configure_leases
from sm_workflows.contracts import _reset_registry
from sm_workflows.core.tenancy import install_guard, tenant_scope
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import arm_reset, make_db_state

DEFAULT_TENANT = "default"


@pytest.fixture(autouse=True)
def _default_tenant(request):
    """Every test runs with ``default`` bound - what a single-tenant host binds.
    Synchronous and autouse so it is set up before any async fixture:
    pytest-asyncio runs each async fixture and test in a *copy* of this context,
    so the binding reaches all of them.

    ``@pytest.mark.unbound_tenant`` opts a test out.
    """
    if request.node.get_closest_marker("unbound_tenant") is not None:
        yield None
        return
    with tenant_scope(DEFAULT_TENANT):
        yield DEFAULT_TENANT


@pytest.fixture(autouse=True)
def _arm_database_reset():
    """Every test starts from an empty database (a no-op on SQLite)."""
    arm_reset()
    yield


@pytest_asyncio.fixture
async def db_state() -> AsyncIterator[Any]:
    """In-memory SQLite by default; Postgres when ``SM_TEST_DATABASE_URL`` says so.

    The fail-closed tenancy guard is installed, as the module does at startup.
    """
    state = await make_db_state()
    install_guard(state.sync_session_class)
    yield state
    await state.engine.dispose()


@pytest_asyncio.fixture
async def db(db_state) -> AsyncIterator[AsyncSession]:
    async with db_state.session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def file_db_state(tmp_path) -> AsyncIterator[Any]:
    """Like ``db_state``, but SQLite gets a file and one connection per session,
    so two sessions really race (``tests.pg_support.make_db_state``). Postgres
    is unchanged."""
    state = await make_db_state(file=tmp_path / "workflows.db")
    install_guard(state.sync_session_class)
    yield state
    await state.engine.dispose()


@pytest.fixture
def sf(db_state):
    """The session factory the engine and the API tests open sessions from."""
    return db_state.session_factory


@pytest.fixture(autouse=True)
def _registry():
    """Each test registers its own definitions."""
    _reset_registry()
    yield
    _reset_registry()


@pytest.fixture(autouse=True)
def _leases(clock):
    """An in-process lease backend on the test clock: a lease expires when the
    test moves the clock, never in real time."""
    configure_leases(InProcessLeaseBackend(clock=clock.timestamp))
    yield
    configure_leases(None)


@pytest.fixture(autouse=True)
def dispatched(captured_tasks):
    """Every ``workflows.advance`` send is recorded, never published.

    Eager mode makes ``enqueue_after_commit`` publish inline at commit (no
    publisher thread), so a test can assert right after its commit.
    """
    from celery import current_app

    before = current_app.conf.task_always_eager
    current_app.conf.task_always_eager = True
    yield captured_tasks
    current_app.conf.task_always_eager = before


@pytest.fixture(autouse=True)
def _secret():
    """The root secret resume tokens are minted under."""
    from sm_workflows.core import secret

    secret.set_secret_provider(lambda: "workflows-test-secret")
    yield
    secret.set_secret_provider(None)


@pytest.fixture(autouse=True)
def _isolate_notifications_worker(monkeypatch):
    """Prevent unit tests from touching an on-disk host DB via ``notify_in_worker``.

    Tests that exercise notifications bind ``worker_session_factory`` to their own
    in-memory test database (with notifications tables created).
    """
    try:
        from sm_notifications.core import worker as notif_worker
    except ImportError:
        return

    def _unwired() -> Any:
        raise RuntimeError("notifications worker_session_factory not wired in this test")

    monkeypatch.setattr(notif_worker, "worker_session_factory", _unwired)


@pytest_asyncio.fixture
async def notif_sf(db_state, monkeypatch):
    """Add notifications, users, and tenants tables to ``db_state`` and wire worker DB."""
    from types import SimpleNamespace

    from background_tasks.core import sync_db
    from sm_notifications.core import worker as notif_worker
    from sm_notifications.models import Base as NotifBase
    from tenants.models import Base as TenantsBase
    from users.models import Base as UsersBase

    async with db_state.engine.begin() as conn:
        for meta in (NotifBase.metadata, UsersBase.metadata, TenantsBase.metadata):
            await conn.run_sync(meta.create_all)
    monkeypatch.setattr(notif_worker, "worker_session_factory", lambda: db_state.session_factory)
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=False, default_tenant_id="default"),
    )
    return db_state.session_factory
