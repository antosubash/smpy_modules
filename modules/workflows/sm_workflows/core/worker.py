"""The workflows runtime in a Celery worker, which never builds the app."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from simple_module_core.runtime.leases import LeaseBackend

__all__ = [
    "current_leases",
    "join_eager_tasks",
    "leases_from",
    "reset_worker_runtime",
    "run_platform",
    "worker_session_factory",
]

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_engine: tuple[int, tuple[Any, ...], Any] | None = None


def _config() -> tuple[str, Any, dict[str, int]]:
    from background_tasks.core import sync_db

    return sync_db.async_database_url(), sync_db.engine_tenancy(), sync_db.database_options()


def worker_session_factory() -> Any:
    """This process's async session factory on the worker's database."""
    global _engine
    from background_tasks.worker.principals import principal_revision, worker_principal_registry
    from simple_module_db import init_db
    from simple_module_db.models.listeners import attach_session_listeners
    from simple_module_db.queries.principals import bind_principal_registry
    from simple_module_db.scoping.query_filter import bind_engine_policy
    from sqlalchemy.pool import NullPool

    from sm_workflows.core.tenancy import install_guard

    url, policy, options = _config()
    key = (
        url,
        policy.tenant_strict,
        policy.default_tenant_id,
        tuple(sorted(options.items())),
        principal_revision(),
    )
    pid = os.getpid()
    with _lock:
        if _engine is not None and _engine[:2] == (pid, key):
            return _engine[2].session_factory
        _forget()
        state = init_db(
            url,
            poolclass=NullPool,
            connect_timeout=options.get("connect_timeout", 10),
            statement_timeout_ms=options.get("statement_timeout_ms", 0),
            idle_in_tx_timeout_ms=options.get("idle_in_tx_timeout_ms", 0),
        )
        attach_session_listeners(state.sync_session_class)
        bind_engine_policy(state.engine.sync_engine, policy)
        install_guard(state.sync_session_class)
        bind_principal_registry(state.session_factory, worker_principal_registry())
        _engine = (pid, key, state)
        return state.session_factory


def _forget() -> None:
    """Drop the cached engine (safe across prefork)."""
    global _engine
    if _engine is not None:
        _engine[2].engine.sync_engine.dispose(close=_engine[0] == os.getpid())
    _engine = None


def reset_worker_runtime() -> None:
    """Forget the engine (``worker_process_init``, tests)."""
    with _lock:
        _forget()


def _loop_running() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


_eager: set[threading.Thread] = set()
_leases: contextvars.ContextVar[LeaseBackend | None] = contextvars.ContextVar(
    "workflows_leases", default=None
)


def current_leases() -> LeaseBackend | None:
    """The lease backend set by :func:`leases_from`, or ``None`` for the process-wide one."""
    return _leases.get()


@contextmanager
def leases_from(backend: LeaseBackend | None) -> Iterator[None]:
    """Take run leases from *backend* instead of the process-wide one (the
    eager runner's own event loop cannot use the app's pooled engine)."""
    token = _leases.set(backend)
    try:
        yield
    finally:
        _leases.reset(token)


def _run_in_thread(main: Callable[[], Awaitable[Any]]) -> None:
    """``asyncio.run`` on a thread of its own, in a copy of this context.

    An eager publish (``task_always_eager``, the no-worker dev host) runs the
    task inside the request's event loop, which cannot start a nested one.
    The thread is not joined: blocking the loop while the task waits for a
    database lock another request on that loop holds (SQLite's single
    writer) would stall both until the lock times out. A failure is logged,
    as a worker would; the sweep relaunches anything left undone. The copied
    context keeps the correlation id and execution context.
    """
    context = contextvars.copy_context()

    def target() -> None:
        try:
            context.run(asyncio.run, main())  # type: ignore[arg-type]
        except Exception:
            logger.exception("workflows: eager task failed")
        finally:
            _eager.discard(thread)

    thread = threading.Thread(target=target, name="workflows-eager-task")
    _eager.add(thread)
    thread.start()


def join_eager_tasks(timeout: float | None = None) -> None:
    """Wait for eager tasks started from a running loop (tests, shutdown),
    including the ones those tasks start in turn."""
    while threads := list(_eager):
        for thread in threads:
            thread.join(timeout)
            if thread.is_alive():
                return


def _thread_leases() -> Any:
    """The lease backend an eager thread uses: the app's database leases sit
    on its pooled engine, bound to the request's loop, so the thread takes
    them on the worker's pool-less engine instead. Others serve any loop."""
    from simple_module_core.runtime.leases import get_leases
    from simple_module_db.engine.leases import DbLeaseBackend

    if not isinstance(get_leases(), DbLeaseBackend):
        return None
    worker_session_factory()
    assert _engine is not None  # set by worker_session_factory
    return DbLeaseBackend(_engine[2].engine)


def run_platform[T](body: Callable[[Any], Awaitable[T]]) -> T | None:
    """Run a platform body (enumerates tenants itself) with no tenant bound.

    From inside a running loop (eager mode) the body runs in the background
    and this returns ``None`` at once.
    """
    from simple_module_db import no_tenant

    factory = worker_session_factory()

    async def main() -> T:
        with no_tenant():
            return await body(factory)

    if _loop_running():
        leases = _thread_leases()

        async def threaded() -> T:
            with leases_from(leases):
                return await main()

        _run_in_thread(threaded)
        return None
    return asyncio.run(main())
