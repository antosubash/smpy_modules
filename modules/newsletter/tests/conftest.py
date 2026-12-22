"""Shared fixtures for the newsletter tests.

``_default_tenant``: every newsletter table the ORM writes carries
``MultiTenantMixin``, whose column is ``NOT NULL`` and stamped from the bound
tenant at flush, so a fixture that inserts a row needs one bound.

``_arm_database_reset``: on Postgres it is what makes the *first* database a
test asks for a clean one (see :func:`tests.pg_support.arm_reset`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from sm_newsletter.core.tenancy import tenant_scope
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import arm_reset, make_db_state

DEFAULT_TENANT = "default"


@pytest.fixture(autouse=True)
def _default_tenant(request):
    """Every test runs with ``default`` bound - what a single-tenant host binds.
    Synchronous and autouse so it is set up before any async fixture:
    pytest-asyncio runs each async fixture and test in a *copy* of this context,
    so the binding reaches all of them.

    ``@pytest.mark.unbound_tenant`` opts a test out. Bound with the module's own
    ``tenant_scope``, as its entry points do.
    """
    if request.node.get_closest_marker("unbound_tenant") is not None:
        yield None
        return
    with tenant_scope(DEFAULT_TENANT):
        yield DEFAULT_TENANT


@pytest.fixture(autouse=True)
def _restore_secret_provider(monkeypatch):
    """``register_settings`` installs a process-global secret provider; put the
    previous one back so it cannot leak into the next test."""
    from sm_newsletter.core import crypto

    monkeypatch.setattr(crypto.sealed, "_provider", crypto.sealed._provider)
    monkeypatch.setattr(crypto.sealed, "_app", crypto.sealed._app)


@pytest.fixture(autouse=True)
def _empty_console_outbox():
    """The console transport keeps sent mail in a module-global dict; empty it
    around every test, or what one test sent shows up in another's outbox
    under xdist, depending on which tests share a worker."""
    from sm_newsletter.sending.transport import console

    console._outbox.clear()
    yield
    console._outbox.clear()


@pytest.fixture(autouse=True)
def _arm_database_reset():
    """Every test starts from an empty database (a no-op on SQLite)."""
    arm_reset()
    yield


@pytest.fixture(autouse=True)
def _clear_records_model_cache():
    """Records caches compiled validators by ``(type_id, key, version)``. Every
    test's fresh database hands out ``type_id`` 1 again, so a ``news`` list
    with a ``tags`` field after one without would validate against the stale
    model (records' own conftest does the same)."""
    from sm_records.schema.compile import clear_model_cache

    clear_model_cache()
    yield
    clear_model_cache()


@pytest_asyncio.fixture
async def db_state() -> AsyncIterator[Any]:
    """In-memory SQLite by default; Postgres when ``SM_TEST_DATABASE_URL`` says so."""
    state = await make_db_state()
    yield state
    await state.engine.dispose()


@pytest_asyncio.fixture
async def db(db_state) -> AsyncIterator[AsyncSession]:
    async with db_state.session_factory() as session:
        yield session
