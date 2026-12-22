"""Shared fixtures for the notifications tests.

``_default_tenant``: every notifications table carries ``MultiTenantMixin``,
whose column is ``NOT NULL`` and stamped from the bound tenant at flush, so a
test that inserts a row needs one bound.

``_arm_database_reset``: on Postgres it is what makes the *first* database a
test asks for a clean one (see :func:`tests.pg_support.arm_reset`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from sm_notifications.core.tenancy import install_guard, tenant_scope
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
def _no_task_runs(captured_tasks):
    """``notify()`` kicks ``notifications.deliver`` on commit; record it, never run it.

    Eager Celery would otherwise run the task on a thread for real: against the
    worker's own database (``background_tasks.sync_db``, which these tests never
    migrate) and, with no started app in this process, through a headless app it
    would build. That is not about the installed services (the worker path no
    longer touches them); it keeps unit tests off a database they do not own.
    Tests that want the kick ask for ``captured_tasks`` (this same instance).
    """
    yield captured_tasks


@pytest.fixture(autouse=True)
def _arm_database_reset():
    """Every test starts from an empty database (a no-op on SQLite)."""
    arm_reset()
    yield


@pytest.fixture(autouse=True)
def _restore_secret_provider(monkeypatch):
    """Restore the process-wide notifications crypto secret provider after each test."""
    from sm_notifications.core import crypto

    monkeypatch.setattr(crypto, "_secret_provider", crypto._secret_provider)
    monkeypatch.setattr(crypto, "_attached", crypto._attached)


@pytest.fixture(autouse=True)
def _restore_installed_settings(monkeypatch):
    """Restore the process-wide services and live app after each test, so settings one
    test installs are not the defaults of the next app a test builds."""
    from sm_notifications.core import settings

    monkeypatch.setattr(settings, "_current", settings._current)
    monkeypatch.setattr(settings, "_live_app", settings._live_app)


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


@pytest.fixture
def sf(db_state):
    """The session factory tests open sessions from."""
    return db_state.session_factory
