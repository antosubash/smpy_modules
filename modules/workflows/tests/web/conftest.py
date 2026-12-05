"""HTTP fixtures: the app over the test database, plain and with a session (CSRF)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sm_workflows.contracts import Run, WaitTimeout
from sm_workflows.engine import advance_run

from tests.api.support import Decision, start
from tests.engine.support import Empty, define
from tests.web.support import build_app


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


async def _approval(run: Run, data: Empty) -> dict:
    await run.token("approve", role="admin")
    await run.token("mine", ttl=timedelta(hours=1), user_id="u-1")
    await run.step("notify", lambda: "sent")
    try:
        decision = await run.wait_for("approve", model=Decision, timeout=timedelta(hours=1))
    except WaitTimeout:
        return {"status": "expired"}
    return {"approved": decision.approved, "note": decision.note}


@pytest_asyncio.fixture
async def waiting_run(sf, clock) -> str:
    """A run parked on the ``approve`` wait (bound to the ``admin`` role), with a
    second token ``mine`` bound to user ``u-1``."""
    clock.freeze()
    define("t.approval", _approval)
    run_id = (await start(sf, "t.approval")).run_id
    await advance_run(sf, run_id)
    return run_id
