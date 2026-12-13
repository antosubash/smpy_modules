"""Bridge framework ``EventBus`` events to outbound webhook delivery safely.

Callers pass an explicit ``payload_fn`` so only vetted, non-secret, non-PII
fields are serialized into webhook payloads. Failures are logged by exception
class and swallowed so webhook dispatch never breaks the originating event.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from simple_module_db import finalize_session

from sm_webhooks.contracts.emit import emit_event
from sm_webhooks.core.tenancy import DEFAULT_TENANT, tenant_scope, valid_tenant

logger = logging.getLogger(__name__)

PayloadBuilder = Callable[[Any], dict[str, Any] | None]
TenantResolver = Callable[[Any], str | None]


def _default_tenant(event: Any) -> str:
    raw = getattr(event, "tenant_id", None)
    return raw if isinstance(raw, str) and valid_tenant(raw) else DEFAULT_TENANT


def bind_bus_event(
    bus: Any,
    app: Any,
    event_cls: type[Any],
    event_name: str,
    payload_fn: PayloadBuilder,
    *,
    tenant_fn: TenantResolver | None = None,
) -> None:
    """Subscribe ``event_cls`` on ``bus`` and emit ``event_name`` webhooks in a fresh session."""
    resolve_tenant = tenant_fn or _default_tenant

    async def handler(event: Any) -> None:
        try:
            payload = payload_fn(event)
            if payload is None:
                return
            tenant_id = resolve_tenant(event)
            if not tenant_id or not valid_tenant(tenant_id):
                return
            factory = app.state.sm.db.session_factory
            with tenant_scope(tenant_id):
                async with factory() as session:
                    await emit_event(session, event_name, payload, tenant_id=tenant_id)
                    await finalize_session(session)
        except Exception as exc:
            logger.warning(
                "webhooks: event bus bridge for %s failed (%s)",
                event_name,
                type(exc).__name__,
            )

    bus.subscribe(event_cls, handler)
