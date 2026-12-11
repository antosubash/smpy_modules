"""The Celery side: the reconcile task runs through the worker runtime, with no app.

Synchronous tests on purpose - a prefork child has no running event loop, and
the task body starts its own (``asyncio.run``).
"""

from __future__ import annotations

import asyncio
import logging
import os

import pytest
from background_tasks.core import sync_db
from sm_newsletter import tasks
from sm_newsletter.core import worker
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.core.tenancy._guard import is_guarded
from sm_newsletter.models import Suppression
from sqlalchemy import select

from tests.pg_support import USING_POSTGRES, make_db_state
from tests.support.records_seed import seed_list, seed_subscriber

pytestmark = pytest.mark.skipif(
    USING_POSTGRES, reason="the worker test points sync_db at its own SQLite file"
)


@pytest.fixture
def worker_db(tmp_path):
    """A file database the worker reaches only through ``sync_db``'s URL, with
    one unsubscribed subscriber on a list in tenant ``default``."""
    db_file = tmp_path / "worker.db"

    async def seed():
        state = await make_db_state(file=db_file)
        await seed_list(state, "default")
        await seed_subscriber(state, "default", "ada@example.org", "unsubscribed")
        await state.engine.dispose()

    asyncio.run(seed())
    sync_db.set_database_url(f"sqlite:///{db_file}")
    worker.reset_worker_runtime()
    yield db_file
    worker.reset_worker_runtime()
    sync_db.set_database_url(None)
    sync_db.dispose_sync_engine()


async def _sources(db_file) -> list[str]:
    state = await make_db_state(file=db_file)
    with tenant_scope("default"):
        async with state.session_factory() as s:
            rows = list((await s.execute(select(Suppression.source))).scalars())
    await state.engine.dispose()
    return rows


@pytest.mark.unbound_tenant
def test_reconcile_task_runs_through_the_worker_runtime(worker_db, caplog):
    with caplog.at_level(logging.INFO, logger=tasks.__name__):
        summary = tasks.reconcile_suppressions()
    assert summary == {"lists": 1, "suppressed": 1, "failed": 0}
    assert asyncio.run(_sources(worker_db)) == ["reconcile"]
    assert "1 list(s), 1 new suppression(s), 0 failed" in caplog.text
    assert tasks.reconcile_suppressions()["suppressed"] == 0  # idempotent


def test_the_task_unbinds_the_callers_tenant(worker_db):
    """Run under the suite's bound ``default``: the platform pass unbinds it,
    or the contract's tenant enumeration would refuse."""
    assert tasks.reconcile_suppressions()["lists"] == 1


async def test_eager_task_runs_in_background_from_running_loop(worker_db):
    """Eager mode: calling a task inside a running event loop runs it on an
    unjoined background thread with the worker's NullPool engine and returns
    ``None`` at once without blocking the caller's loop."""
    assert tasks.reconcile_suppressions() is None
    worker.join_eager_tasks(5)
    assert await _sources(worker_db) == ["reconcile"]


async def test_eager_task_does_not_block_running_loop_and_copies_context(monkeypatch):
    import threading

    from simple_module_core.runtime.correlation import correlation_id

    factory = object()
    seen: list[tuple[object, int, str]] = []
    release = threading.Event()

    async def fake_reconcile(session_factory, *, now):
        release.wait(5)
        seen.append((session_factory, threading.get_ident(), correlation_id.get()))
        return {"lists": 0, "suppressed": 0, "failed": 0}

    monkeypatch.setattr(worker, "worker_session_factory", lambda: factory)
    monkeypatch.setattr("sm_newsletter.core.suppression.reconcile.reconcile_async", fake_reconcile)
    token = correlation_id.set("req-nl-7")
    try:
        assert tasks.reconcile_suppressions() is None
    finally:
        correlation_id.reset(token)
    await asyncio.sleep(0)  # loop stays free while worker thread waits
    assert seen == []
    release.set()
    worker.join_eager_tasks(5)
    ((used, thread_id, corr),) = seen
    assert (used, corr) == (factory, "req-nl-7")
    assert thread_id != threading.get_ident()


async def test_eager_background_task_errors_are_logged(monkeypatch, caplog):
    async def boom(session_factory, *, now):
        raise LookupError("nope")

    monkeypatch.setattr(worker, "worker_session_factory", lambda: object())
    monkeypatch.setattr("sm_newsletter.core.suppression.reconcile.reconcile_async", boom)
    with caplog.at_level("ERROR", logger="sm_newsletter.core.worker"):
        assert tasks.reconcile_suppressions() is None
        worker.join_eager_tasks(5)
    assert "eager task failed" in caplog.text


async def test_join_eager_tasks_recovers_from_thread_start_failure(monkeypatch):
    import threading

    async def noop(factory: object) -> None:
        return None

    monkeypatch.setattr(worker, "worker_session_factory", object)

    def fail_start(self: threading.Thread) -> None:
        raise RuntimeError("start failed")

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    with pytest.raises(RuntimeError, match="start failed"):
        worker.run_platform(noop)
    worker.join_eager_tasks(1)


def test_worker_engine_is_guarded_and_rebuilt_in_a_forked_child(worker_db, monkeypatch):
    first = worker.worker_session_factory()
    assert worker.worker_session_factory() is first
    assert is_guarded(worker._engine[2].sync_session_class)
    pid = os.getpid()
    monkeypatch.setattr(os, "getpid", lambda: pid + 1)
    assert worker.worker_session_factory() is not first


def test_worker_process_init_forgets_the_runtime(worker_db):
    worker.worker_session_factory()
    tasks.forget_parent_runtime()
    assert worker._engine is None


def test_the_task_is_registered_under_its_name():
    from celery import current_app
    from sm_newsletter.task_config import RECONCILE_SUPPRESSIONS

    assert RECONCILE_SUPPRESSIONS in current_app.tasks
    assert not hasattr(tasks, "BEAT_SCHEDULE")  # one place, or the entry doubles
