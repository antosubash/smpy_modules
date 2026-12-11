"""The Celery side: the task runs through the worker runtime, with no app.

Synchronous tests on purpose - a prefork child has no running event loop, and
the task body starts its own (``asyncio.run``).
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime

import pytest
from background_tasks.core import sync_db
from sm_events import tasks
from sm_events.core import worker
from sm_events.core.tenancy import tenant_scope
from sm_events.core.tenancy._guard import is_guarded
from sm_events.models import Calendar, Event

from tests.pg_support import USING_POSTGRES, make_db_state
from tests.support.calendars import seed_event

pytestmark = pytest.mark.skipif(
    USING_POSTGRES, reason="the worker test points sync_db at its own SQLite file"
)

PAST = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.fixture
def worker_db(tmp_path, monkeypatch):
    """A file database the worker reaches only through ``sync_db``'s URL, with one
    due event in tenant ``default``."""
    from background_tasks.worker import principals
    from simple_module_core.access.principals import PrincipalRegistry

    registry = PrincipalRegistry()
    monkeypatch.setattr(principals, "worker_principal_registry", lambda: registry)
    db_file = tmp_path / "worker.db"

    async def seed():
        state = await make_db_state(file=db_file)
        with tenant_scope("default"):
            async with state.session_factory() as s:
                cal = Calendar(slug="c", name="c", owner_id="o")
                s.add(cal)
                await s.flush()
                await seed_event(s, cal, title="due", status="draft", publish_at=PAST)
                await s.commit()
        await state.engine.dispose()

    asyncio.run(seed())
    sync_db.set_database_url(f"sqlite:///{db_file}")
    worker.reset_worker_runtime()
    yield db_file
    worker.reset_worker_runtime()
    sync_db.set_database_url(None)
    sync_db.dispose_sync_engine()


async def _statuses(db_file) -> list[str]:
    state = await make_db_state(file=db_file)
    with tenant_scope("default"):
        async with state.session_factory() as s:
            from sqlalchemy import select

            rows = list((await s.execute(select(Event.status))).scalars())
    await state.engine.dispose()
    return rows


def test_the_task_unbinds_the_callers_tenant(worker_db):
    """Run under the suite's bound ``default``: the platform pass unbinds it, or
    the tenant enumeration would refuse."""
    assert tasks.publish_due() == {"tenants": 1, "published": 1, "failed": 0}
    assert asyncio.run(_statuses(worker_db)) == ["published"]
    assert tasks.publish_due() == {"tenants": 0, "published": 0, "failed": 0}  # redelivery


async def test_a_task_body_refuses_a_running_loop():
    with pytest.raises(RuntimeError, match="event loop"):
        tasks.publish_due()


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
    from sm_events.task_config import PUBLISH_DUE

    assert PUBLISH_DUE in current_app.tasks
    assert not hasattr(tasks, "BEAT_SCHEDULE")  # one place, or the entry doubles


def test_the_import_task_unbinds_the_callers_tenant(worker_db):
    """``run_import`` is a platform body too: under the suite's bound ``default`` it must not
    nest into the import's own tenant (an import that is not there answers ``gone``)."""
    assert tasks.run_import("default", 12345) == "gone"
    assert tasks.run_import("not a tenant", 1) == "gone"


async def test_the_import_task_refuses_a_running_loop():
    with pytest.raises(RuntimeError, match="event loop"):
        tasks.run_import("default", 1)


def test_the_janitor_task_runs_through_the_worker_runtime(worker_db):
    summary = tasks.janitor()
    assert set(summary) >= {"tenants", "deleted", "relaunched", "tokens"}


def test_worker_factory_binds_and_refreshes_the_framework_principal_registry(
    worker_db, monkeypatch
):
    from background_tasks.worker import principals
    from simple_module_core.access.principals import PRINCIPALS_KEY

    first = worker.worker_session_factory()
    assert first.kw["info"][PRINCIPALS_KEY] is principals.worker_principal_registry()
    revision = principals.principal_revision()
    monkeypatch.setattr(principals, "principal_revision", lambda: revision + 1)
    second = worker.worker_session_factory()
    assert second is not first
    assert second.kw["info"][PRINCIPALS_KEY] is principals.worker_principal_registry()


def test_worker_db_handles_eager_tracking_audit_log_and_ambient_env(worker_db, monkeypatch, caplog):
    """Regression for #531 and #541: eager ``.apply()`` with ``audit_log`` installed and
    ambient host env vars set must not fail or log missing-table errors."""
    from background_tasks.models import TaskExecution, TaskStatus
    from sqlalchemy import select

    try:
        from audit_log import models as audit_models
    except ImportError:  # pragma: no cover - exercised only without `audit_log`
        audit_models = None

    monkeypatch.setenv("SM_DATABASE_URL", "postgresql+asyncpg://invalid:invalid@127.0.0.1:1/nope")
    monkeypatch.setenv("SM_MULTI_TENANT", "true")

    signal_logger = "background_tasks.worker._signal_support"
    with caplog.at_level(logging.ERROR, logger=signal_logger):
        result = tasks.publish_due.apply()
        assert result.get() == {"tenants": 1, "published": 1, "failed": 0}

    signal_errors = [
        r for r in caplog.records if r.name == signal_logger and r.levelno >= logging.ERROR
    ]
    assert signal_errors == []

    async def inspect_records() -> tuple[TaskStatus | None, list[str]]:
        state = await make_db_state(file=worker_db)
        try:
            with tenant_scope("default"):
                async with state.session_factory() as s:
                    event_id = (await s.execute(select(Event.id))).scalar_one()
                    execution = (
                        await s.execute(
                            select(TaskExecution).where(TaskExecution.celery_task_id == result.id)
                        )
                    ).scalar_one_or_none()
                    actions: list[str] = []
                    if audit_models is not None:
                        audit_entry = audit_models.AuditEntry
                        actions = list(
                            (
                                await s.execute(
                                    select(audit_entry.action).where(
                                        audit_entry.entity_type == Event.__name__,
                                        audit_entry.entity_id == str(event_id),
                                    )
                                )
                            ).scalars()
                        )
                    return (execution.status if execution is not None else None, actions)
        finally:
            await state.engine.dispose()

    status, event_audit_actions = asyncio.run(inspect_records())
    assert status == TaskStatus.SUCCESS
    if audit_models is not None:
        assert "updated" in event_audit_actions
