"""HTTP fixtures: the app over the test database, plain and with a session (CSRF)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sm_notifications.contracts import kinds
from sm_notifications.contracts.kinds import NotificationKind, register_kind

from tests.web.support import build_app


@pytest.fixture(autouse=True)
def _kinds(monkeypatch):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind("demo.alpha", "demo.alpha.label"))
    register_kind(
        NotificationKind("other.beta", "other.beta.label", default_channels=frozenset({"in_app"}))
    )


@pytest_asyncio.fixture
async def client(db_state) -> AsyncIterator[AsyncClient]:
    """No session mounted, so ``RequiresCsrf`` lets writes through."""
    app = build_app(db_state)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest_asyncio.fixture
async def csrf_client(db_state) -> AsyncIterator[AsyncClient]:
    """A session mounted, so every write needs the ``X-CSRF-Token`` header."""
    app = build_app(db_state, session=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http
