"""Validation of the ``link`` a notification carries."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlsplit

from sm_notifications.core import constants


def check_link(link: str, public_origin: str) -> str:
    """Return ``link`` if it is safe to render as an href, else raise ``ValueError``.

    A path starting with ``/`` (not ``//``, no backslash), or an absolute http(s)
    URL whose origin is ``public_origin``. A query key that looks like a secret
    (``token``, ``sig``, ...) is refused: the link ends up in an email.
    """
    if not link or len(link) > constants.LINK_LEN:
        raise ValueError("link is empty or too long")
    if any(ch in link for ch in "\\\r\n\t\0") or any(ord(ch) < 0x20 for ch in link):
        raise ValueError("link contains a forbidden character")
    if link.startswith("//"):
        raise ValueError("link must not be protocol-relative")
    if link.startswith("/"):
        parts = urlsplit(link)
    else:
        parts = urlsplit(link)
        origin = f"{parts.scheme}://{parts.netloc}"
        if (
            parts.scheme not in constants.LINK_SCHEMES
            or not public_origin
            or origin.lower() != public_origin.rstrip("/").lower()
        ):
            raise ValueError("link must be a path or an absolute URL on this site")
    for key, _ in parse_qsl(parts.query, keep_blank_values=True):
        if key.lower() in constants.FORBIDDEN_LINK_KEYS:
            raise ValueError(f"link must not carry a {key!r} query parameter")
    return link


def origin_of(db: Any) -> str:
    """The public origin, read through the app on ``db.info['app']`` when there is
    one; ``""`` otherwise (paths only)."""
    app = db.info.get("app") if hasattr(db, "info") else None
    if app is None:
        return ""
    from simple_module_core.modules.app_state import get_host_services
    from simple_module_hosting.pipeline.public_urls import public_origin

    return public_origin(getattr(get_host_services(app), "settings", None))
