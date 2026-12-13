"""Delete a deleted tenant's webhook endpoints and deliveries.

``TenantDeleted`` is delivered at least once, so the handler is idempotent.
Failures are logged by exception class only and swallowed so cleanup never
breaks the event that triggered it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from simple_module_db import finalize_session, mark_written
from sqlalchemy import delete

from sm_webhooks.core.tenancy import tenant_scope, valid_tenant
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint

__all__ = ["delete_tenant_data", "on_tenant_deleted", "subscribe"]

logger = logging.getLogger(__name__)

# Children before parents: deliveries reference endpoints.
_TABLES = tuple(m.__table__ for m in (WebhookDelivery, WebhookEndpoint))  # type: ignore[attr-defined]


async def delete_tenant_data(factory: Callable[[], Any], tenant_id: str) -> int:
    if not valid_tenant(tenant_id):
        return 0
    removed = 0
    with tenant_scope(tenant_id):
        async with factory() as session:
            for table in _TABLES:
                stmt = delete(table).where(table.c.tenant_id == tenant_id)
                removed += int((await session.execute(stmt)).rowcount or 0)
            mark_written(session)
            await finalize_session(session)
    return removed


async def on_tenant_deleted(event: Any, *, factory: Callable[[], Any]) -> int:
    return await delete_tenant_data(factory, event.tenant_id)


def _guarded(
    app: Any, label: str, work: Callable[..., Awaitable[int]]
) -> Callable[[Any], Awaitable[None]]:
    async def handler(event: Any) -> None:
        try:
            removed = await work(event, factory=app.state.sm.db.session_factory)
        except Exception as exc:
            logger.warning("webhooks: cleanup on %s failed (%s)", label, type(exc).__name__)
            return
        if removed:
            logger.info("webhooks: removed %d row(s) (%s)", removed, label)

    return handler


def subscribe(bus: Any, app: Any) -> None:
    """Subscribe tenant teardown handler; session factory is read off ``app`` when it runs."""
    from simple_module_core.tenant_events import TenantDeleted

    bus.subscribe(TenantDeleted, _guarded(app, "tenant deleted", on_tenant_deleted))
