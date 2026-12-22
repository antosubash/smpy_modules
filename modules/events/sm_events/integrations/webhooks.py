"""Optional outbound webhooks for this module's domain events.

Declared at import time for web and worker processes. Without ``simple_module_webhooks`` this
does nothing. Events publishes through the outbox, so every forward is durable.
"""

from __future__ import annotations

from typing import Final

from sm_events.contracts.events import (
    EventCancelled,
    EventDeleted,
    EventPublished,
    EventReinstated,
    EventRescheduled,
    EventRestored,
    EventUnpublished,
    EventUpdated,
    OccurrenceSkipped,
)

__all__ = ["FORWARDS", "register_forwards"]

FORWARDS: Final = (
    (EventPublished, "published"),
    (EventUpdated, "updated"),
    (EventRescheduled, "rescheduled"),
    (EventCancelled, "cancelled"),
    (EventReinstated, "reinstated"),
    (OccurrenceSkipped, "occurrence_skipped"),
    (EventUnpublished, "unpublished"),
    (EventDeleted, "deleted"),
    (EventRestored, "restored"),
)
"""Domain event and the last part of its webhook name (``events.<name>``)."""


def register_forwards() -> None:
    """Declare :data:`FORWARDS` when the webhooks module is installed. Idempotent."""
    try:
        from sm_webhooks.contracts import forward_event
    except ImportError:
        return
    for event_type, key in FORWARDS:
        forward_event(event_type, f"events.{key}", f"events.webhooks.{key}", durable=True)


register_forwards()
