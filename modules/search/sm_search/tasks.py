"""Celery tasks for ``simple_module_search`` (autodiscovered by ``background_tasks``)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from celery import shared_task
from celery.signals import worker_process_init

from sm_search.task_config import DRAIN_OUTBOX, REINDEX_SOURCE

logger = logging.getLogger(__name__)


def _worker_settings() -> Any:
    from background_tasks import settings_for

    from sm_search.core import constants
    from sm_search.core.settings import SearchSettings

    try:
        return settings_for(SearchSettings, constants.PACKAGE)
    except Exception as exc:
        logger.warning(
            "search: stored settings unreadable (%s); using defaults",
            type(exc).__name__,
        )
        return SearchSettings()


def _worker_sources() -> dict[str, Any]:
    """Return search sources registered in this process (or lazily discovered in workers)."""
    from sm_search.contracts.registry import discover_worker_search_sources

    return discover_worker_search_sources()


@shared_task(name=DRAIN_OUTBOX)
def drain_outbox_task(tenant_id: str | None = None) -> dict[str, int] | None:
    """Drain pending ``search_outbox`` entries (``None`` when eager mode runs in background)."""
    from sm_search.core.worker import run_platform
    from sm_search.indexing.service import drain_outbox

    async def body(factory: Any) -> dict[str, int]:
        settings = await asyncio.to_thread(_worker_settings)
        sources = _worker_sources()
        async with factory() as db:
            summary = await drain_outbox(db, sources, tenant_id=tenant_id, settings=settings)
            await db.commit()
            return summary

    return run_platform(body)


@shared_task(name=REINDEX_SOURCE)
def reindex_source_task(tenant_id: str, source_id: str) -> dict[str, Any] | None:
    """Enqueue a reindex_source outbox entry for ``(tenant_id, source_id)``."""
    from sm_search.contracts.outbox import enqueue_reindex_source
    from sm_search.core.tenancy import valid_tenant
    from sm_search.core.worker import run_platform

    if not valid_tenant(tenant_id):
        return {"status": "invalid_tenant"}

    async def body(factory: Any) -> dict[str, Any]:
        async with factory() as db:
            await enqueue_reindex_source(db, tenant_id, source_id)
            await db.commit()
        return {"status": "queued", "tenant_id": tenant_id, "source_id": source_id}

    return run_platform(body)


@worker_process_init.connect(weak=False, dispatch_uid="sm_search.forget_parent_runtime")
def forget_parent_runtime(**_: Any) -> None:
    """A prefork child must not reuse its parent's engine."""
    from sm_search.core.worker import reset_worker_runtime

    reset_worker_runtime()
