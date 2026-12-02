"""Optional Celery tasks for ``simple_module_ai`` (autodiscovered by ``background_tasks``).

Imported only by processes that build the Celery app. Routing, queues, and beat
schedule live in :mod:`sm_ai.task_config`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any

from celery import shared_task
from celery.signals import worker_process_init

from sm_ai.task_config import PURGE_EXPIRED_THREADS

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_engine: tuple[int, tuple[Any, ...], Any] | None = None


def _worker_session_factory() -> Any:
    """Per-process async session factory on ``NullPool`` with the ai tenancy guard."""
    global _engine
    from background_tasks.core import sync_db
    from simple_module_db import init_db
    from simple_module_db.models.listeners import attach_session_listeners
    from simple_module_db.scoping.query_filter import bind_engine_policy
    from sqlalchemy.pool import NullPool

    from sm_ai.core.tenancy import install_guard

    url = sync_db.async_database_url()
    policy = sync_db.engine_tenancy()
    options = sync_db.database_options()
    key = (url, policy.tenant_strict, policy.default_tenant_id, tuple(sorted(options.items())))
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
        _engine = (pid, key, state)
        return state.session_factory


def _forget() -> None:
    global _engine
    if _engine is not None:
        _engine[2].engine.sync_engine.dispose(close=_engine[0] == os.getpid())
    _engine = None


def _configured_retention_days(field_name: str = "thread_retention_days") -> int | None:
    from background_tasks import settings_for

    from sm_ai.core import constants
    from sm_ai.core.settings import AiSettings

    try:
        settings = settings_for(AiSettings, constants.PACKAGE)
        raw = getattr(settings, field_name, None)
        return int(raw) if isinstance(raw, int) else None
    except Exception as exc:
        logger.warning("ai: stored settings unreadable (%s); using defaults", type(exc).__name__)
        return None


@shared_task(name=PURGE_EXPIRED_THREADS)
def purge_expired_threads_task() -> dict[str, int]:
    """Beat task: purge expired idle threads and usage events across all tenants."""
    from simple_module_db import no_tenant

    from sm_ai.threads.retention import purge_expired_threads_all_tenants
    from sm_ai.usage.retention import purge_expired_usage_all_tenants

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "ai.purge_expired_threads starts its own event loop and cannot run on a running one"
        )

    factory = _worker_session_factory()
    thread_days = _configured_retention_days("thread_retention_days")
    usage_days = _configured_retention_days("usage_retention_days")

    async def _run() -> dict[str, int]:
        with no_tenant():
            thread_summary = await purge_expired_threads_all_tenants(
                factory, older_than_days=thread_days
            )
            usage_summary = await purge_expired_usage_all_tenants(
                factory, older_than_days=usage_days
            )
        return {
            "tenants": thread_summary["tenants"],
            "deleted": thread_summary["deleted"],
            "usage_tenants": usage_summary["tenants"],
            "usage_deleted": usage_summary["deleted"],
        }

    summary = asyncio.run(_run())
    logger.info(
        "ai.purge_expired_threads: %d tenant(s), %d thread(s) deleted, %d usage event(s) deleted",
        summary["tenants"],
        summary["deleted"],
        summary["usage_deleted"],
    )
    return summary


@worker_process_init.connect(weak=False, dispatch_uid="sm_ai.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine."""
    with _lock:
        _forget()
