"""Search Celery tasks and eager-mode background execution."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest
from background_tasks.core import sync_db
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from simple_module_db.queries.stored_settings import Base as SettingsBase
from sm_search import tasks
from sm_search.core import worker
from sm_search.core.tenancy import install_guard, tenant_scope
from sm_search.models import Base
from sm_search.models.outbox import SearchOutboxRow
from sqlalchemy import select

from tests.conftest import make_doc, make_memory_source


@pytest.fixture
def worker_db(tmp_path):
    """A file SQLite DB reachable only via ``sync_db``'s URL."""
    db_file = tmp_path / "search_worker.db"

    async def seed() -> None:
        state = init_db(f"sqlite+aiosqlite:///{db_file}")
        attach_session_listeners(state.sync_session_class)
        install_guard(state.sync_session_class)
        async with state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(SettingsBase.metadata.create_all)
            try:
                from audit_log.models import Base as AuditLogBase
            except ImportError:  # pragma: no cover
                pass
            else:
                await conn.run_sync(AuditLogBase.metadata.create_all)
        await state.engine.dispose()

    asyncio.run(seed())
    sync_db.set_database_url(f"sqlite:///{db_file}")
    worker.reset_worker_runtime()
    yield db_file
    worker.join_eager_tasks(5)
    worker.reset_worker_runtime()
    sync_db.set_database_url(None)
    sync_db.dispose_sync_engine()


async def _outbox_rows(db_file) -> list[SearchOutboxRow]:
    state = init_db(f"sqlite+aiosqlite:///{db_file}")
    attach_session_listeners(state.sync_session_class)
    install_guard(state.sync_session_class)
    try:
        with tenant_scope("default"):
            async with state.session_factory() as s:
                return list((await s.execute(select(SearchOutboxRow))).scalars())
    finally:
        await state.engine.dispose()


def test_reindex_and_drain_tasks_run_synchronously(worker_db, monkeypatch):
    src = make_memory_source("articles", {"default": [make_doc()]})
    monkeypatch.setattr(tasks, "_worker_sources", lambda: {"articles": src})

    queued = tasks.reindex_source_task("default", "articles")
    assert queued == {"status": "queued", "tenant_id": "default", "source_id": "articles"}
    assert len(asyncio.run(_outbox_rows(worker_db))) == 1

    summary = tasks.drain_outbox_task("default")
    assert summary is not None
    assert summary["processed"] == 1
    assert summary["failed"] == 0
    assert asyncio.run(_outbox_rows(worker_db)) == []


async def test_eager_tasks_run_in_background_from_running_loop(worker_db, monkeypatch):
    """Eager mode: calling search tasks inside a running loop runs on a background
    thread with the worker's NullPool engine without blocking or cross-loop errors."""
    src = make_memory_source("articles", {"default": [make_doc()]})
    monkeypatch.setattr(tasks, "_worker_sources", lambda: {"articles": src})

    assert tasks.reindex_source_task("default", "articles") is None
    worker.join_eager_tasks(5)
    assert len(await _outbox_rows(worker_db)) == 1

    assert tasks.drain_outbox_task("default") is None
    worker.join_eager_tasks(5)
    assert await _outbox_rows(worker_db) == []


async def test_eager_task_does_not_block_running_loop_and_copies_context(monkeypatch):
    from simple_module_core.runtime.correlation import correlation_id

    seen: list[tuple[Any, int, str]] = []
    committed: list[bool] = []
    release = threading.Event()

    async def fake_drain(db: Any, sources: Any, **kw: Any) -> dict[str, int]:
        release.wait(5)
        seen.append((db, threading.get_ident(), correlation_id.get()))
        return {"paused": 0, "processed": 0, "failed": 0, "coalesced": 0}

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def commit(self) -> None:
            committed.append(True)

    session = FakeSession()
    monkeypatch.setattr(worker, "worker_session_factory", lambda: lambda: session)
    monkeypatch.setattr(tasks, "_worker_sources", dict)
    monkeypatch.setattr("sm_search.indexing.service.drain_outbox", fake_drain)

    token = correlation_id.set("req-search-9")
    try:
        assert tasks.drain_outbox_task() is None
    finally:
        correlation_id.reset(token)
    await asyncio.sleep(0)  # loop stays free while worker thread waits
    assert seen == []
    release.set()
    worker.join_eager_tasks(5)
    ((used, thread_id, corr),) = seen
    assert (used, corr) == (session, "req-search-9")
    assert committed == [True]
    assert thread_id != threading.get_ident()


async def test_eager_background_task_errors_are_logged(monkeypatch, caplog):
    async def boom(*args: Any, **kwargs: Any) -> dict[str, int]:
        raise LookupError("nope")

    class FakeSession:
        async def __aenter__(self) -> object:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(worker, "worker_session_factory", lambda: FakeSession)
    monkeypatch.setattr(tasks, "_worker_sources", dict)
    monkeypatch.setattr("sm_search.indexing.service.drain_outbox", boom)
    with caplog.at_level("ERROR", logger="sm_search.core.worker"):
        assert tasks.drain_outbox_task() is None
        worker.join_eager_tasks(5)
    assert "eager task failed" in caplog.text


async def test_join_eager_tasks_handles_start_failure_and_concurrent_join(monkeypatch):
    """A failed Thread.start() is removed from _eager, and concurrent join_eager_tasks()
    never observes an unstarted thread."""

    async def noop(factory: Any) -> None:
        return None

    orig_start = threading.Thread.start
    monkeypatch.setattr(worker, "worker_session_factory", object)

    def fail_start(self: threading.Thread) -> None:
        raise RuntimeError("start failed")

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    with pytest.raises(RuntimeError, match="start failed"):
        worker.run_platform(noop)
    worker.join_eager_tasks(1)

    entered = threading.Event()
    joining = threading.Event()
    proceed = threading.Event()
    join_errors: list[BaseException] = []

    def gated_start(self: threading.Thread) -> None:
        entered.set()
        joining.wait(5)
        proceed.wait(5)
        orig_start(self)

    def waiter() -> None:
        entered.wait(5)
        joining.set()
        try:
            worker.join_eager_tasks(5)
        except BaseException as exc:
            join_errors.append(exc)

    monkeypatch.setattr(threading.Thread, "start", gated_start)
    joiner = threading.Thread(target=waiter)
    orig_start(joiner)
    try:

        def release_once_joining() -> None:
            joining.wait(5)
            proceed.set()

        releaser = threading.Thread(target=release_once_joining)
        orig_start(releaser)
        worker.run_platform(noop)
        releaser.join(5)
        joiner.join(5)
    finally:
        joining.set()
        proceed.set()
        joiner.join(5)
    assert not joiner.is_alive()
    assert join_errors == []
    worker.join_eager_tasks(5)
