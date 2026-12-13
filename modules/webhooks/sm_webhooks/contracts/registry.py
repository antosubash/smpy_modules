"""Process-wide import-time registry of outbound webhook event types."""

from __future__ import annotations

from sm_webhooks.contracts.types import WebhookEventSpec
from sm_webhooks.core import constants

__all__ = ["all_events", "get_event", "register_event"]

_REGISTRY: dict[str, WebhookEventSpec] = {}


def _validate_name(name: str) -> None:
    if (
        not name
        or len(name) > constants.EVENT_NAME_LEN
        or constants.EVENT_NAME_SEP not in name.strip(constants.EVENT_NAME_SEP)
        or constants.EVENT_WILDCARD in name
        or any(ch.isspace() for ch in name)
    ):
        raise ValueError(
            f"webhook event name must be <module>.<event>, at most {constants.EVENT_NAME_LEN} chars"
        )


def register_event(
    name: str,
    label_key: str,
    description_key: str | None = None,
) -> WebhookEventSpec:
    """Register an outbound webhook event type. Equal re-registration is a no-op."""
    _validate_name(name)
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
