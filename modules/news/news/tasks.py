"""Optional Celery tasks for ``simple_module_news`` (autodiscovered)."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any

from celery import shared_task
from celery.signals import worker_process_init

from news.task_config import TRANSLATE_DRAFT

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_engine: tuple[int, tuple[Any, ...], Any] | None = None


def _worker_session_factory() -> Any:
    """Per-process async session factory on ``NullPool`` with news' tenancy guard."""
    global _engine
    from background_tasks.core import sync_db
    from simple_module_db import init_db
    from simple_module_db.models.listeners import attach_session_listeners
    from simple_module_db.scoping.query_filter import bind_engine_policy
    from sqlalchemy.pool import NullPool

    from news.core.tenancy import install_guard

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


@shared_task(name=TRANSLATE_DRAFT)
def translate_draft(tenant_id: str, job_id: int) -> str:
    """Run article translation ``job_id`` to completion for ``tenant_id``."""
    from simple_module_db import current_tenant_id, no_tenant

    from news.content.translation.runner import run_translation_job_async

    bound = current_tenant_id.get()
    if bound is not None and bound != tenant_id:
        raise RuntimeError(
            f"news.translate_draft refuses tenant {tenant_id!r} "
            f"while tenant {bound!r} is already bound"
        )

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "news.translate_draft starts its own event loop and cannot run on a running one"
        )

    factory = _worker_session_factory()
    from news.core import constants, live

    def _on_progress(_completed: int, _total: int) -> None:
        live.broadcast_translation_job_sync(
            job_id, event=constants.REALTIME_EVENT_PROGRESS, tenant_id=tenant_id
        )

    async def _run() -> str:
        with no_tenant():
            return await run_translation_job_async(
                factory, tenant_id=tenant_id, job_id=job_id, on_progress=_on_progress
            )

    try:
        outcome = asyncio.run(_run())
    except Exception:
        live.broadcast_translation_job_sync(
            job_id, event=constants.REALTIME_EVENT_FAILED, tenant_id=tenant_id
        )
        raise
    if outcome in ("completed", "failed"):
        event = (
            constants.REALTIME_EVENT_COMPLETED
            if outcome == "completed"
            else constants.REALTIME_EVENT_FAILED
        )
        live.broadcast_translation_job_sync(job_id, event=event, tenant_id=tenant_id)
    return outcome


@worker_process_init.connect(weak=False, dispatch_uid="news.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine."""
    with _lock:
        _forget()
