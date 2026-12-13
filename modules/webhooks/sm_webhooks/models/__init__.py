"""SQLModel tables for ``simple_module_webhooks``."""

from __future__ import annotations

from sm_webhooks.models._base import Base
from sm_webhooks.models.delivery import WebhookDelivery
from sm_webhooks.models.endpoint import WebhookEndpoint

__all__ = ["Base", "WebhookDelivery", "WebhookEndpoint"]
