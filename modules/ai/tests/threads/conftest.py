"""Async SQLite fixture for Thread Store and retention tests."""

from __future__ import annotations

import pytest_asyncio
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from sm_ai.core.tenancy import install_guard
from sm_ai.models import Base


@pytest_asyncio.fixture
async def thread_db(tmp_path):
    """Isolated async SQLite DB with framework listeners and ai tenancy guard."""
    db_path = tmp_path / "ai_threads.db"
    state = init_db(f"sqlite+aiosqlite:///{db_path}")
    attach_session_listeners(state.sync_session_class)
    install_guard(state.sync_session_class)
    async with state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield state.session_factory
    finally:
        await state.engine.dispose()
