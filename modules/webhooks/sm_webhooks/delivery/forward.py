"""Subscribe the declared domain-event forwards and queue their deliveries.

A durable forward runs from the ``background_tasks`` outbox: its delivery rows
commit with the mark that the event was handled, so they are queued once however
often it is retried. Any other forward runs in process just after the producer's
commit, on a session of its own; a failure there is logged and the event is lost.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from simple_module_core.eventing.durable_events import DurableContext, serialize_event
from simple_module_core.eventing.events import EventBus
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session

from sm_webhooks.contracts.emit import emit_event
from sm_webhooks.contracts.forwarding import all_forwards
from sm_webhooks.core.tenancy import tenant_scope

__all__ = ["envelope", "subscribe"]

logger = logging.getLogger(__name__)

NO_ENDPOINT_SECONDS = 1.0
"""How long an in-process forward trusts that a tenant has no endpoint for it.

A bulk write publishes one event per row, and each lookup costs a session and a
query while the request waits. Kept short: an endpoint added meanwhile, perhaps
in another process, misses events for no longer than this.
"""


def envelope(name: str, event: Any, event_id: str) -> dict[str, Any]:
    """The JSON body of a forwarded event; ``tenant_id`` is internal and left out."""
    data = serialize_event(event)
    data.pop("tenant_id", None)
    return {
        "event": name,
        "event_id": event_id,
        "timestamp": utcnow().isoformat(),
        "data": data,
    }


async def _emit(db: Any, name: str, event: Any) -> list[uuid.UUID]:
    event_id = str(uuid.uuid4())
    return await emit_event(
        db, name, envelope(name, event, event_id), event_id=event_id, tenant_id=event.tenant_id
    )


def _session_factory(app: Any) -> Any:
    if app is not None:
        return app.state.sm.db.session_factory
    from sm_webhooks.core.worker import worker_session_factory

    return worker_session_factory()


def _durable_handler(name: str) -> Callable[[Any, DurableContext], Awaitable[None]]:
    async def handler(event: Any, ctx: DurableContext) -> None:
        await _emit(ctx.db, name, event)

    return handler


def _in_process_handler(name: str, app: Any) -> Callable[[Any], Awaitable[None]]:
    skip_until: dict[str, float] = {}

    async def handler(event: Any) -> None:
        tenant = event.tenant_id
        if time.monotonic() < skip_until.get(tenant, 0.0):
            return
        try:
            with tenant_scope(tenant):
                async with _session_factory(app)() as db:
                    queued = await _emit(db, name, event)
                    await finalize_session(db)
            if queued:
                skip_until.pop(tenant, None)
            else:
                skip_until[tenant] = time.monotonic() + NO_ENDPOINT_SECONDS
        except Exception as exc:
            logger.warning("webhooks: could not queue %s (%s)", name, type(exc).__name__)

    return handler


def subscribe(bus: EventBus, app: Any) -> None:
    """Subscribe every declared forward. ``app`` is ``None`` in a worker."""
    for forward in all_forwards():
        if forward.durable:
            # Outbox rows are keyed by this name: renaming it strands undelivered ones.
            bus.subscribe_durable(
                forward.event_type,
                _durable_handler(forward.name),
                name=f"sm_webhooks.forward.{forward.name}",
            )
        else:
            bus.subscribe(forward.event_type, _in_process_handler(forward.name, app))
