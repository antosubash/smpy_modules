"""Optional AI discovery, billing subject lookup, and job dispatch for pagebuilder."""

from __future__ import annotations

import logging
from importlib.util import find_spec
from typing import Any

from pagebuilder.content.translation.runner import run_translation_job_async
from pagebuilder.task_config import QUEUE_DEFAULT

__all__ = [
    "ai_chat_ready",
    "ai_installed",
    "celery_eager",
    "enqueue",
    "launch",
    "resolve_billing_subject",
]

logger = logging.getLogger(__name__)


def ai_installed() -> bool:
    """True when the optional ``simple_module_ai`` package is installed."""
    return find_spec("sm_ai") is not None


def ai_chat_ready() -> bool:
    """True when ``sm_ai`` is installed and its ``chat`` slot is configured."""
    if not ai_installed():
        return False
    from sm_ai.contracts import status

    return bool(status().get("chat", False))


def resolve_billing_subject(request: Any, fallback_tenant_id: str) -> str:
    """Resolve the billing subject (``user:<id>`` in user mode, else ``fallback_tenant_id``)."""
    if not ai_installed():
        return fallback_tenant_id
    from sm_ai.contracts import billing_subject_for_request

    return billing_subject_for_request(request, fallback_tenant_id)


def celery_eager() -> bool:
    """Whether Celery runs inline (tests, dev host without a broker, or celery absent)."""
    try:
        from celery import current_app
    except ImportError:
        return True
    return bool(current_app.conf.task_always_eager)  # pyright: ignore[reportAttributeAccessIssue]


def enqueue(tenant_id: str, job_id: int) -> None:
    """Enqueue one translation slice on the shared ``celery`` queue."""
    from pagebuilder.tasks import translate_draft

    translate_draft.s(tenant_id, job_id).apply_async(queue=QUEUE_DEFAULT)  # pyright: ignore[reportCallIssue]


async def launch(app: Any, *, tenant_id: str, job_id: int) -> None:
    """Dispatch ``job_id`` to Celery, or run its slices inline when Celery is eager."""
    if not celery_eager():
        enqueue(tenant_id, job_id)
        return
    factory = app.state.sm.db.session_factory
    while (
        await run_translation_job_async(factory, tenant_id=tenant_id, job_id=job_id) == "more"
    ):
        pass
