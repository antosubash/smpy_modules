"""Validation of the ``link`` a notification carries."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from sm_notifications.core import constants


def check_link(link: str, public_origin: str) -> str:
    """Return ``link`` if it is safe to render as an href, else raise ``ValueError``.

    A path starting with ``/`` (not ``//``, no backslash), or an absolute http(s)
    URL whose origin is ``public_origin``. A query or fragment key that looks like
    a secret (``token``, ``sig``, ...) is refused: the link ends up in an email.
    """
    if not link or len(link) > constants.LINK_LEN:
        raise ValueError("link is empty or too long")
    if "\\" in link or any(ord(ch) < 0x20 for ch in link):
        raise ValueError("link contains a forbidden character")
    if link.startswith("//"):
        raise ValueError("link must not be protocol-relative")
    parts = urlsplit(link)
    if not link.startswith("/"):
        origin = f"{parts.scheme}://{parts.netloc}"
        if (
            parts.scheme not in constants.LINK_SCHEMES
            or not public_origin
            or origin.lower() != public_origin.rstrip("/").lower()
        ):
            raise ValueError("link must be a path or an absolute URL on this site")
    for part in (parts.query, parts.fragment):
        for key, _ in parse_qsl(part, keep_blank_values=True):
            if key.lower() in constants.FORBIDDEN_LINK_KEYS:
                raise ValueError(f"link must not carry a {key!r} parameter")
    return link
