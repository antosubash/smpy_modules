"""``WorkflowTestRunner``: drive real runs to completion inline, on a test clock.

No Celery and no real sleeps: while a runner is open every advance the engine
would send goes to the runner's own queue instead
(:func:`sm_workflows.engine.dispatch.set_local_dispatch`), and
:meth:`WorkflowTestRunner.run_until_idle` drains it, sweeping for due runs
between rounds. Moving the ``clock`` fixture is how a sleep or a wait timeout
passes.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from datetime import timedelta
from types import TracebackType
from typing import Any, Self

from pydantic import BaseModel
from simple_module_db.models.listeners import current_tenant_id
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col

from sm_workflows import api
from sm_workflows.contracts.types import ResumeResult, Started
from sm_workflows.core.notifications import LocalNotifier, set_local_notifier
from sm_workflows.core.status import RunStatus
from sm_workflows.core.tenancy import DEFAULT_TENANT, tenant_scope
from sm_workflows.engine import advance_run, store
from sm_workflows.engine.dispatch import LocalDispatch, set_local_dispatch
from sm_workflows.engine.sweep import sweep
from sm_workflows.models import WorkflowRun

__all__ = ["RunNotIdle", "WorkflowTestRunner"]


class RunNotIdle(AssertionError):  # noqa: N818 - reads as the assertion it is
    """``run_until_idle`` still had work after ``max_rounds`` rounds."""


def _session_factory(source: Any) -> async_sessionmaker[AsyncSession]:
    if isinstance(source, async_sessionmaker):
        return source
    return source.state.sm.db.session_factory


class WorkflowTestRunner:
    """Start, advance and resume runs in-process.

    ``source`` is an app (its ``state.sm.db.session_factory``) or an
    ``async_sessionmaker``; ``clock`` is the ``clock`` fixture (needed by
    :meth:`advance`). Runs go in the tenant bound when each call is made, or
    ``tenant`` (default ``"default"``) when none is. Close the runner (``async
    with``, :meth:`close`, or the ``workflow_runner`` fixture) to give
    dispatch back to Celery.
    """

    def __init__(self, source: Any, clock: Any = None, *, tenant: str | None = None) -> None:
        self._sf = _session_factory(source)
        self._clock = clock
        self._tenant = tenant
        self._queue: list[str] = []
        self._previous: LocalDispatch | None = set_local_dispatch(self._enqueue)
        self._previous_notifier: LocalNotifier | None = set_local_notifier(self._notify)
        self._open = True
        self.last_started: Started | None = None

    # -- lifecycle --------------------------------------------------------

    def close(self) -> None:
        if self._open:
            set_local_dispatch(self._previous)
            set_local_notifier(self._previous_notifier)
            self._open = False

    async def _notify(self, *, tenant_id: str, **kwargs: Any) -> list[Any]:
        from sm_notifications.contracts import notify

        with tenant_scope(tenant_id):
            async with self._sf() as db:
                created = await notify(db, **kwargs)
                await db.commit()
                return list(created)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _enqueue(self, run_id: str, tenant_id: str, countdown: float | None) -> None:
        del tenant_id, countdown  # a countdown that is not due yet advances to NOT_RUNNABLE
        self._queue.append(run_id)

    @contextlib.contextmanager
    def _scope(self) -> Iterator[None]:
        bound = current_tenant_id.get()
        if bound is not None and self._tenant in (None, bound):
            yield
            return
        with tenant_scope(self._tenant or DEFAULT_TENANT):
            yield

    # -- driving runs -----------------------------------------------------

    async def start(
        self, name: str, input: BaseModel | dict[str, Any] | None = None, **kw: Any
    ) -> str:
        """``start_workflow`` in a session of its own, committed; returns the run id.

        ``kw`` goes to ``start_workflow`` (``key``, ``claims``,
        ``initiator_user_id``); the ``Started`` is kept as ``last_started``.
        """
        with self._scope():
            async with self._sf() as db:
                started = await api.start_workflow(db, name, input or {}, **kw)
                await db.commit()
        self.last_started = started
        return started.run_id

    async def run_until_idle(self, run_id: str | None = None, *, max_rounds: int = 50) -> RunStatus:
        """Advance every queued run, sweep, repeat until nothing is left to do;
        returns the status of ``run_id`` (default: the last run started)."""
        for _ in range(max_rounds):
            if not self._queue:
                await sweep(self._sf)
                if not self._queue:
                    return await self.status(run_id)
            batch = list(dict.fromkeys(self._queue))
            self._queue.clear()
            for queued in batch:
                await advance_run(self._sf, queued)
        raise RunNotIdle(f"runs still had work after {max_rounds} rounds")

    async def advance(self, run_id: str | None = None, **delta: float) -> RunStatus:
        """Move the clock by ``timedelta(**delta)`` (``days=3``), then
        :meth:`run_until_idle`."""
        if self._clock is None:
            raise RuntimeError("WorkflowTestRunner.advance needs the clock fixture")
        self._clock.advance(timedelta(**delta))
        return await self.run_until_idle(run_id)

    async def resume(self, token: str, payload: Any, *, principal: Any = None) -> ResumeResult:
        """``resume`` in a session of its own, committed. The advance it
        queues runs on the next :meth:`run_until_idle`."""
        with self._scope():
            async with self._sf() as db:
                result = await api.resume(db, token, payload, principal=principal)
                await db.commit()
        return result

    # -- reading runs -----------------------------------------------------

    def _id(self, run_id: str | None) -> str:
        if run_id is not None:
            return run_id
        if self.last_started is None:
            raise ValueError("no run id given and no run started through this runner")
        return self.last_started.run_id

    async def get(self, run_id: str | None = None) -> WorkflowRun:
        """The run's row (detached): ``output``, ``error``, ``wake_at`` and the rest."""
        with self._scope():
            async with self._sf() as db:
                stmt = select(WorkflowRun).where(col(WorkflowRun.id) == self._id(run_id))
                run = (await db.execute(stmt)).scalar_one()
                db.expunge(run)
                return run

    async def status(self, run_id: str | None = None) -> RunStatus:
        return RunStatus((await self.get(run_id)).status)

    async def steps(self, run_id: str | None = None) -> list[store.StepRecord]:
        """The run's recorded calls, in ``seq`` order."""
        with self._scope():
            async with self._sf() as db:
                return [store.record_of(s) for s in await store.load_steps(db, self._id(run_id))]
