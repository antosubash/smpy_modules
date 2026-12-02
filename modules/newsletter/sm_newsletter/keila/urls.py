"""Validation and normalisation for Keila instance base URLs."""

from __future__ import annotations

from urllib.parse import quote, urlsplit, urlunsplit

from sm_newsletter.core.constants import MAX_KEILA_BASE_URL


def encode_resource_id(raw_id: str) -> str:
    """URL-encode a Keila resource id, rejecting empty or path-separator values."""
    if not raw_id or "/" in raw_id or "\\" in raw_id:
        raise ValueError("Invalid Keila resource id")
    return quote(raw_id, safe="")

_DISALLOWED_CHARS = frozenset(
    {*(chr(c) for c in range(0x20)), "\x7f", "\x85", "\u2028", "\u2029"}
)


def normalise_base_url(raw: str) -> str:
    """Validate and normalise a Keila base URL; empty string is allowed.

    Allows ``http://`` and ``https://``, rejects control characters, embedded
    credentials (``@``), query strings and fragments, and strips trailing ``/``.
    Never repeats the input in error messages.
    """
    if not isinstance(raw, str):
        raise ValueError("Keila base URL must be a string")
    if any(ch in _DISALLOWED_CHARS for ch in raw):
        raise ValueError("Keila base URL must not contain control characters")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if len(cleaned) > MAX_KEILA_BASE_URL:
        raise ValueError(f"Keila base URL must be at most {MAX_KEILA_BASE_URL} characters")
    if "?" in cleaned or "#" in cleaned:
        raise ValueError("Keila base URL must not contain a query string or fragment")
    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError("Keila base URL must start with http:// or https://")
    if not parts.netloc or not parts.hostname:
        raise ValueError("Keila base URL must include a host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("Keila base URL must not contain credentials")
    # Accessing parts.port validates that any explicit port is an integer in 0..65535.
    try:
        port = parts.port
    except ValueError:
        raise ValueError("Keila base URL has an invalid port") from None
    if port is not None and port == 0:
        raise ValueError("Keila base URL has an invalid port")
    path = parts.path.rstrip("/")
    normalised = urlunsplit((scheme, parts.netloc, path, "", ""))
    if len(normalised) > MAX_KEILA_BASE_URL:
        raise ValueError(f"Keila base URL must be at most {MAX_KEILA_BASE_URL} characters")
    return normalised
