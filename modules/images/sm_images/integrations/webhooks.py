"""Optional outbound webhooks for this module's domain events.

Declared at import time for web and worker processes. Without ``simple_module_webhooks`` this
does nothing. ``ImageProcessed`` goes through the outbox and is durable; the
others are best effort. ``PromptResultReviewed`` stays internal: it names the
reviewer.
"""

from __future__ import annotations

from typing import Final

from sm_images.contracts.events import (
    CollectionDeleted,
    CollectionVisibilityChanged,
    ImageAdded,
    ImageProcessed,
)

__all__ = ["FORWARDS", "register_forwards"]

FORWARDS: Final = (
    (ImageAdded, "added"),
    (ImageProcessed, "processed"),
    (CollectionVisibilityChanged, "collection_visibility_changed"),
    (CollectionDeleted, "collection_deleted"),
)
"""Domain event and the last part of its webhook name (``images.<name>``)."""


def register_forwards() -> None:
    """Declare :data:`FORWARDS` when the webhooks module is installed. Idempotent."""
    try:
        from sm_webhooks.contracts import forward_event
    except ImportError:
        return
    for event_type, key in FORWARDS:
        forward_event(
            event_type,
            f"images.{key}",
            f"images.webhooks.{key}",
            durable=event_type is ImageProcessed,
        )


register_forwards()
