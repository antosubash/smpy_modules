"""Shared ASCII/header-safe validation for webhook event names and IDs."""

from __future__ import annotations

from sm_webhooks.core import constants


def is_header_safe_ascii(value: str) -> bool:
    """Return True if ``value`` contains only printable non-whitespace ASCII characters."""
    return bool(value) and all(0x21 <= ord(ch) <= 0x7E for ch in value)


def normalize_event_name(raw: str, *, allow_strip: bool = True) -> str:
    """Validate and normalize a ``<module>.<event>`` name; raises ``ValueError`` on error."""
    name = raw.strip() if allow_strip else raw
    if (
        not name
        or len(name) > constants.EVENT_NAME_LEN
        or not is_header_safe_ascii(name)
        or constants.EVENT_WILDCARD in name
        or constants.EVENT_NAME_SEP not in name
        or any(not part for part in name.split(constants.EVENT_NAME_SEP))
    ):
        raise ValueError(
            f"webhook event name must be ASCII <module>.<event>, at most "
            f"{constants.EVENT_NAME_LEN} chars"
        )
    return name


def validate_event_id(raw: str) -> str:
    """Validate and normalize an outbound ``X-Webhook-Id`` header value."""
    cleaned = raw.strip()
    if (
        not cleaned
        or len(cleaned) > constants.EVENT_ID_LEN
        or not is_header_safe_ascii(cleaned)
    ):
        raise ValueError(
            f"webhook event_id must be printable ASCII, at most {constants.EVENT_ID_LEN} chars"
        )
    return cleaned
