"""Public cross-module contracts for ``simple_module_webhooks``.

Other modules may import ONLY from ``sm_webhooks.contracts``.
"""

from __future__ import annotations

from sm_webhooks.contracts._worker import emit_event_in_worker
from sm_webhooks.contracts.emit import emit_event
from sm_webhooks.contracts.forwarding import forward_event
from sm_webhooks.contracts.registry import all_events, get_event, register_event
from sm_webhooks.contracts.types import WebhookEventSpec

__all__ = [
    "WebhookEventSpec",
    "all_events",
    "emit_event",
    "emit_event_in_worker",
    "forward_event",
    "get_event",
    "register_event",
]
