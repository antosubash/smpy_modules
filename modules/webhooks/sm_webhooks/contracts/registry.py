"""Process-wide import-time registry of outbound webhook event types."""

from __future__ import annotations

from sm_webhooks.contracts.types import WebhookEventSpec
from sm_webhooks.core import constants
from sm_webhooks.core.validation import normalize_event_name

__all__ = ["all_events", "get_event", "register_event"]

_REGISTRY: dict[str, WebhookEventSpec] = {}


def register_event(
    name: str,
    label_key: str,
    description_key: str | None = None,
) -> WebhookEventSpec:
    """Register an outbound webhook event type. Equal re-registration is a no-op."""
    normalize_event_name(name, allow_strip=False)
    if not label_key or not label_key.strip():
        raise ValueError("label_key must be a non-empty translation key")
    spec = WebhookEventSpec(name=name, label_key=label_key, description_key=description_key)
    existing = _REGISTRY.get(name)
    if existing is None:
        _REGISTRY[name] = spec
    elif existing != spec:
        raise ValueError(f"webhook event {name!r} is already registered differently")
    return spec


def get_event(name: str) -> WebhookEventSpec:
    """Return the registered event spec for ``name``; raises ``KeyError`` if unknown."""
    return _REGISTRY[name]


def all_events() -> list[WebhookEventSpec]:
    """Return all registered webhook event specs sorted by name."""
    return [spec for _, spec in sorted(_REGISTRY.items())]


# Built-in test event is always registered.
register_event(
    constants.EVENT_TEST,
    label_key=constants.EVENT_TEST_LABEL_KEY,
    description_key=constants.EVENT_TEST_DESC_KEY,
)
