"""Contract types for ``simple_module_webhooks``."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WebhookEventSpec:
    """Metadata describing one outbound webhook event type."""

    name: str
    label_key: str
    description_key: str | None = None
