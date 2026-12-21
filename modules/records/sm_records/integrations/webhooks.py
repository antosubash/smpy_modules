"""Optional outbound webhooks for this module's domain events.

Declared at import time for web and worker processes. Without ``simple_module_webhooks`` this
does nothing. Records publishes in process, after the commit, so delivery is
queued best effort.
"""

from __future__ import annotations

from typing import Final

from sm_records.contracts.events import (
    FormSubmitted,
    RecordCreated,
    RecordPurged,
    RecordRestored,
    RecordTrashed,
    RecordUpdated,
    SubscriptionChanged,
)

__all__ = ["FORWARDS", "register_forwards"]

FORWARDS: Final = (
    (RecordCreated, "created"),
    (RecordUpdated, "updated"),
    (RecordTrashed, "trashed"),
    (RecordRestored, "restored"),
    (RecordPurged, "purged"),
    (FormSubmitted, "form_submitted"),
    (SubscriptionChanged, "subscription_changed"),
)
"""Domain event and the last part of its webhook name (``records.<name>``)."""


def register_forwards() -> None:
    """Declare :data:`FORWARDS` when the webhooks module is installed. Idempotent."""
    try:
        from sm_webhooks.contracts import forward_event
    except ImportError:
        return
    for event_type, key in FORWARDS:
        forward_event(event_type, f"records.{key}", f"records.webhooks.{key}")


register_forwards()
