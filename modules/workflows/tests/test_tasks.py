"""The Celery tasks, their light config, and the framework ``ScheduledJob``."""

from __future__ import annotations

import subprocess
import sys
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from simple_module_core.runtime.schedule import ScheduleRegistry
from simple_module_test import run_schedule
from sm_workflows import task_config, tasks
from sm_workflows.core import worker
from sm_workflows.core.constants import QUEUE, SWEEP_EXPIRES_SECONDS, TASK_ADVANCE, TASK_SWEEP
from sm_workflows.core.status import RunStatus
from sm_workflows.engine.sweep import SweepSummary
from sm_workflows.module import WorkflowsModule

from tests.engine.support import insert_run


def test_task_config_routes_and_beat():
    assert {QUEUE} == task_config.QUEUES
    assert task_config.TASK_ROUTES == {
        TASK_ADVANCE: {"queue": QUEUE},
        TASK_SWEEP: {"queue": QUEUE},
    }
    (entry,) = task_config.BEAT_SCHEDULE.values()
    assert entry == {
        "task": TASK_SWEEP,
        "schedule": 30.0,
        "options": {"queue": QUEUE, "expires": 25},
    }


def test_tasks_are_registered_under_their_names():
    assert tasks.advance_task.name == TASK_ADVANCE
    assert tasks.sweep_task.name == TASK_SWEEP


def test_task_modules_import_light():
    """A worker imports every module's tasks at boot: no app, engine or models."""
    code = (
        "import sys, sm_workflows.task_config, sm_workflows.tasks\n"
        "heavy = [m for m in ('sm_workflows.engine', 'sm_workflows.models', "
        "'sm_workflows.api', 'sm_workflows.module', 'sqlmodel') if m in sys.modules]\n"
        "assert not heavy, heavy\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_advance_task_runs_on_the_worker_session_factory(monkeypatch):
    factory = object()
    seen: list[tuple[Any, str]] = []
    discovered: list[bool] = []

    async def fake_advance(session_factory: Any, run_id: str) -> Any:
        seen.append((session_factory, run_id))
        return SimpleNamespace(value="completed")

    monkeypatch.setattr(worker, "worker_session_factory", lambda: factory)
    monkeypatch.setattr("sm_workflows.engine.advance_run", fake_advance)
    monkeypatch.setattr(
        "sm_workflows.contracts.registry.discover_definitions", lambda: discovered.append(True)
    )

    assert tasks.advance_task.run("run-1") == "completed"
    assert seen == [(factory, "run-1")]
    assert discovered == [True]


async def test_advance_task_runs_in_the_background_from_a_running_loop(monkeypatch):
    """Eager mode: the after-commit publish runs the task inside a request's loop.

    The task runs on its own thread and the loop is not blocked meanwhile.
    """
    import asyncio
    import threading

    from simple_module_core.runtime.correlation import correlation_id

    factory = object()
    seen: list[tuple[Any, str, int, str]] = []
    release = threading.Event()

    async def fake_advance(session_factory: Any, run_id: str) -> Any:
        release.wait(5)
        seen.append((session_factory, run_id, threading.get_ident(), correlation_id.get()))
        return SimpleNamespace(value="completed")

    monkeypatch.setattr(worker, "worker_session_factory", lambda: factory)
    monkeypatch.setattr("sm_workflows.engine.advance_run", fake_advance)
    token = correlation_id.set("req-42")
    try:
        assert tasks.advance_task.run("run-1") is None
    finally:
        correlation_id.reset(token)
    await asyncio.sleep(0)  # the loop is free while the task waits
    assert seen == []
    release.set()
    worker.join_eager_tasks(5)
    ((used, run_id, thread, corr),) = seen
    assert (used, run_id, corr) == (factory, "run-1", "req-42")
    assert thread != threading.get_ident()


async def test_background_task_errors_are_logged(monkeypatch, caplog):
    async def boom(session_factory: Any, run_id: str) -> Any:
        raise LookupError("nope")

    monkeypatch.setattr(worker, "worker_session_factory", lambda: object())
    monkeypatch.setattr("sm_workflows.engine.advance_run", boom)
    with caplog.at_level("ERROR", logger="sm_workflows.core.worker"):
        assert tasks.advance_task.run("run-1") is None
        worker.join_eager_tasks(5)
    assert "eager task failed" in caplog.text


def test_sweep_task_runs_on_the_worker_session_factory(monkeypatch):
    factory = object()
    seen: list[Any] = []

    async def fake_sweep(session_factory: Any) -> SweepSummary:
        seen.append(session_factory)
        return SweepSummary(woken=2, relaunched=1)

    monkeypatch.setattr(worker, "worker_session_factory", lambda: factory)
    monkeypatch.setattr("sm_workflows.engine.sweep.sweep", fake_sweep)

    assert tasks.sweep_task.run() == {"woken": 2, "relaunched": 1, "stuck_failed": 0}
    assert seen == [factory]


def test_module_registers_the_sweep_schedule():
    registry = ScheduleRegistry()
    WorkflowsModule().register_schedules(registry)
    job = registry.get(TASK_SWEEP)
    assert job is not None
    assert (job.scope, job.interval_seconds, job.ttl, job.timeout) == ("platform", 30.0, 25.0, 20.0)


def test_beat_expiry_and_job_ttl_share_one_constant():
    registry = ScheduleRegistry()
    WorkflowsModule().register_schedules(registry)
    job = registry.get(TASK_SWEEP)
    assert job is not None
    (entry,) = task_config.BEAT_SCHEDULE.values()
    assert entry["options"]["expires"] == job.ttl == SWEEP_EXPIRES_SECONDS


async def test_run_schedule_sweeps_through_the_app(sf, clock, dispatched):
    clock.freeze()
    registry = ScheduleRegistry()
    WorkflowsModule().register_schedules(registry)
    app = FastAPI()
    app.state.sm = SimpleNamespace(schedules=registry, db=SimpleNamespace(session_factory=sf))
    run_id = await insert_run(
        sf, "t.any", status=RunStatus.SLEEPING.value, wake_at=clock.now - timedelta(seconds=1)
    )

    result = await run_schedule(app, TASK_SWEEP)

    assert result.status == "succeeded", result.error
    (sent,) = dispatched.assert_enqueued(TASK_ADVANCE, args=[run_id])
    assert sent.options["queue"] == QUEUE
    assert sent.options["headers"]["sm_tenant_id"] == "default"


async def test_startup_discovers_definitions(monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(
        "sm_workflows.contracts.registry.discover_definitions", lambda: calls.append(True)
    )
    await WorkflowsModule().on_startup(FastAPI())
    assert calls == [True]


async def test_eager_threads_take_database_leases_on_the_worker_engine(monkeypatch):
    """The app's database leases sit on its pooled engine, bound to the request's
    loop; an eager thread takes them on the worker's pool-less engine."""
    from simple_module_db.engine.leases import DbLeaseBackend
    from sm_workflows.engine import advance

    def engine(name: str) -> Any:
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), label=name)

    worker_engine = engine("worker")
    seen: list[Any] = []

    async def fake_advance(session_factory: Any, run_id: str) -> Any:
        seen.append(advance._leases.get())
        return SimpleNamespace(value="completed")

    monkeypatch.setattr(
        "simple_module_core.runtime.leases.get_leases", lambda: DbLeaseBackend(engine("app"))
    )
    monkeypatch.setattr(worker, "worker_session_factory", lambda: object())
    monkeypatch.setattr(worker, "_engine", (0, (), SimpleNamespace(engine=worker_engine)))
    monkeypatch.setattr("sm_workflows.engine.advance_run", fake_advance)

    assert tasks.advance_task.run("run-1") is None
    worker.join_eager_tasks(5)
    ((backend,),) = [seen]
    assert isinstance(backend, DbLeaseBackend)
    assert backend._engine is worker_engine
    assert advance._leases.get() is None
