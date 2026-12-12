"""Optional Celery tasks for ``simple_module_pagebuilder`` (autodiscovered by ``background_tasks``).

Imported only by processes that build the Celery app. Routing and queue names
live in :mod:`pagebuilder.task_config`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any

from celery import shared_task
from celery.signals import worker_process_init

from pagebuilder.task_config import BULK_SUGGEST_ALT_TEXT, TRANSLATE_DRAFT

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_engine: tuple[int, tuple[Any, ...], Any] | None = None


def _worker_session_factory() -> Any:
    """Per-process async session factory on ``NullPool`` with pagebuilder's tenant guard."""
    global _engine
    from background_tasks.core import sync_db
    from simple_module_db import init_db
    from simple_module_db.models.listeners import attach_session_listeners
    from simple_module_db.scoping.query_filter import bind_engine_policy
    from sqlalchemy.pool import NullPool

    from pagebuilder.core.tenancy import install_guard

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


def _worker_settings() -> Any:
    from background_tasks import settings_for

    from pagebuilder.core.settings import PagebuilderSettings

    try:
        return settings_for(PagebuilderSettings, "pagebuilder")
    except Exception as exc:
        logger.warning(
            "pagebuilder: stored settings unreadable (%s); using defaults", type(exc).__name__
        )
        return PagebuilderSettings()


def _report_progress(processed: int, total: int) -> None:
    try:
        from background_tasks.worker.task_heartbeat import heartbeat

        heartbeat(progress=(processed, total), phase="suggesting")
    except Exception:  # pragma: no cover - defensive when heartbeat unavailable
        logger.debug("pagebuilder: heartbeat skipped", exc_info=True)


@shared_task(name=BULK_SUGGEST_ALT_TEXT)
def bulk_suggest_alt_text(
    tenant_id: str,
    locale: str,
    run_id: str,
    *,
    billing_subject: str | None = None,
    folder: str | None = None,
    unfiled_only: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    """Generate alt-text suggestions for one tenant's images without mutating them."""
    from pagebuilder.media.ai_bulk import run_bulk_suggest_alt_text_async
    from pagebuilder.media.media_files import resolve_media_root

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "pagebuilder.bulk_suggest_alt_text starts its own event loop "
            "and cannot run on a running one"
        )

    factory = _worker_session_factory()
    settings = _worker_settings()
    media_root = resolve_media_root(settings.media_root)

    from pagebuilder.core import live

    def _on_progress(processed: int, total: int) -> None:
        _report_progress(processed, total)
        live.broadcast_bulk_alt_text_sync(
            run_id, event=live.REALTIME_EVENT_PROGRESS, tenant_id=tenant_id
        )

    try:
        result = asyncio.run(
            run_bulk_suggest_alt_text_async(
                factory,
                tenant_id=tenant_id,
                billing_subject=billing_subject,
                locale=locale,
                run_id=run_id,
                media_root=media_root,
                media_url_prefix=settings.media_url_prefix,
                folder=folder,
                unfiled_only=unfiled_only,
                limit=limit,
                on_progress=_on_progress,
            )
        )
    except Exception:
        live.broadcast_bulk_alt_text_sync(
            run_id, event=live.REALTIME_EVENT_FAILED, tenant_id=tenant_id
        )
        raise
    suggestions = result.get("suggestions") or []
    has_any_success = any(bool(s.get("suggested_alt_text")) for s in suggestions)
    final_event = (
        live.REALTIME_EVENT_FAILED
        if (result.get("error") and not has_any_success)
        else live.REALTIME_EVENT_COMPLETED
    )
    live.broadcast_bulk_alt_text_sync(run_id, event=final_event, tenant_id=tenant_id)
    return result


@shared_task(name=TRANSLATE_DRAFT)
def translate_draft(tenant_id: str, job_id: int) -> str:
    """Run page translation ``job_id`` to completion for ``tenant_id``."""
    from simple_module_db import current_tenant_id, no_tenant

    from pagebuilder.content.translation.runner import run_translation_job_async

    bound = current_tenant_id.get()
    if bound is not None and bound != tenant_id:
        raise RuntimeError(
            f"pagebuilder.translate_draft refuses tenant {tenant_id!r} "
            f"while tenant {bound!r} is already bound"
        )

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "pagebuilder.translate_draft starts its own event loop and cannot run on a running one"
        )

    factory = _worker_session_factory()

    async def _run() -> str:
        with no_tenant():
            return await run_translation_job_async(factory, tenant_id=tenant_id, job_id=job_id)

    return asyncio.run(_run())


@worker_process_init.connect(weak=False, dispatch_uid="pagebuilder.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine."""
    with _lock:
        _forget()
