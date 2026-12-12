"""Wire-safe HTTPS unsubscribe URL validation and construction (RFC 8058 §3.1)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Final
from urllib.parse import urlsplit

from sm_notifications.core import constants

_HOST_RE: Final = re.compile(r"^(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])$")
_PATH_RE: Final = re.compile(r"^[A-Za-z0-9._~/-]*$")


def https_origin(public_base: str) -> str:
    """Normalized HTTPS origin/base URL per RFC 8058 §3.1, or ``""`` if unsuitable."""
    raw = public_base.strip()
    if (
        not raw
        or not raw.isascii()
        or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "<>" for c in raw)
    ):
        return ""
    try:
        parsed = urlsplit(raw)
        _ = parsed.port  # validates numeric 0..65535 range
    except ValueError:
        return ""
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or not _HOST_RE.fullmatch(host)
        or not _PATH_RE.fullmatch(parsed.path)
    ):
        return ""
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return ""
    return f"https://{parsed.netloc}{parsed.path.rstrip('/')}"


def build_unsubscribe_link(
    runtime: Any,
    sign_fn: Any,
    *,
    tenant_id: str,
    user_id: str,
    scope: str,
    now: datetime | None = None,
) -> str | None:
    """Signed wire-safe HTTPS unsubscribe URL for ``runtime``, or ``None`` if unavailable."""
    base = https_origin(str(getattr(runtime, "public_base_url", "") or ""))
    secret = str(getattr(runtime, "signing_secret", "") or "")
    if not base or not secret:
        return None
    try:
        token = sign_fn(secret, tenant_id=tenant_id, user_id=user_id, scope=scope, now=now)
    except ValueError:
        return None
    url = f"{base}{constants.UNSUBSCRIBE_PREFIX}{token}"
    return url if len(url) <= constants.MAX_UNSUBSCRIBE_URL_LEN else None
