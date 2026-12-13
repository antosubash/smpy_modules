"""Worker-side webhook emission (``emit_event_in_worker``) for Celery tasks."""

from __future__ import annotations

import uuid
from typing import Any

from simple_module_db import finalize_session

from sm_webhooks.contracts.emit import emit_event
from sm_webhooks.core.tenancy import tenant_scope
from sm_webhooks.core.worker import worker_session_factory


async def emit_event_in_worker(
    event_name: str,
    payload: dict[str, Any],
    *,
    tenant_id: str,
    event_id: str | None = None,
) -> list[uuid.UUID]:
    """Emit a webhook event from a Celery task using the worker's own session factory."""
    factory = worker_session_factory()
    with tenant_scope(tenant_id):
        async with factory() as session:
            ids = await emit_event(
                session,
                event_name,
                payload,
                event_id=event_id,
                tenant_id=tenant_id,
            )
            await finalize_session(session)
            return ids
