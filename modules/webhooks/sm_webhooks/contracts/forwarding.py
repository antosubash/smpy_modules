"""Declare a domain event as an outbound webhook (``forward_event``).

A producing module calls this at import time, so the web process and every
Celery worker know the forward. Nothing is subscribed here: the mounted
webhooks module does that (:mod:`sm_webhooks.delivery.forward`), so on a host
that installs the package without mounting it a forward has no effect.
"""

from __future__ import annotations

from dataclasses import dataclass

from simple_module_core.eventing.events import Event

from sm_webhooks.contracts.registry import register_event
from sm_webhooks.contracts.types import WebhookEventSpec

__all__ = ["EventForward", "all_forwards", "forward_event"]


@dataclass(frozen=True)
class EventForward:
    """One domain event class and the webhook event it is sent as."""

    event_type: type[Event]
    name: str
    durable: bool


_FORWARDS: dict[str, EventForward] = {}


def forward_event(
    event_type: type[Event],
    name: str,
    label_key: str,
    description_key: str | None = None,
    *,
    durable: bool = False,
) -> WebhookEventSpec:
    """Send every published ``event_type`` as webhook ``name``. Equal re-registration is a no-op.

    The event must carry ``tenant_id``: it picks the endpoints and is left out of
    the payload. Every other field is sent, so forward only events whose fields
    may leave the app.

    Set ``durable=True`` only when the producer publishes ``event_type`` through
    ``bus.publish_durable`` or ``publish_durable_or_inline``. The delivery is then
    queued from the outbox and survives a crash. Otherwise it is queued just after
    the commit, best effort.
    """
    if "tenant_id" not in getattr(event_type, "__dataclass_fields__", {}):
        raise ValueError(f"{event_type.__name__} must carry tenant_id to be sent as a webhook")
    forward = EventForward(event_type=event_type, name=name, durable=durable)
    if _FORWARDS.get(name, forward) != forward:
        raise ValueError(f"webhook event {name!r} already forwards another event")
    spec = register_event(name, label_key, description_key)
    _FORWARDS[name] = forward
    return spec


def all_forwards() -> list[EventForward]:
    """Every declared forward, sorted by webhook event name."""
    return [forward for _, forward in sorted(_FORWARDS.items())]
