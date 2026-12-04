"""The workflows runtime in a Celery worker, which never builds the app."""

from __future__ import annotations

import asyncio
import contextvars
import os
import threading
from collections.abc import Awaitable, Callable
from typing import Any

__all__ = ["reset_worker_runtime", "run_platform", "worker_session_factory"]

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


def _run_in_thread[T](main: Callable[[], Awaitable[T]]) -> T:
    """``asyncio.run`` on a thread of its own, in a copy of this context.

    An eager publish (``task_always_eager``, the no-worker dev host) runs the
    task inside the request's event loop, which cannot start a nested one.
    The copied context keeps the correlation id and execution context.
    """
    context = contextvars.copy_context()
    result: list[T] = []
    error: list[BaseException] = []

    def target() -> None:
        try:
            result.append(context.run(asyncio.run, main()))  # type: ignore[arg-type]
        except BaseException as exc:  # re-raised on the caller's thread
            error.append(exc)

    thread = threading.Thread(target=target, name="workflows-eager-task")
    thread.start()
    thread.join()
    if error:
        raise error[0]
    return result[0]


def run_platform[T](body: Callable[[Any], Awaitable[T]]) -> T:
    """Run a platform body (enumerates tenants itself) with no tenant bound."""
    from simple_module_db import no_tenant

    factory = worker_session_factory()

    async def main() -> T:
        with no_tenant():
            return await body(factory)

    if _loop_running():
        return _run_in_thread(main)
    return asyncio.run(main())
