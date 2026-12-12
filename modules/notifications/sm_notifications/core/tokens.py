"""Signed, short-lived, single-purpose tokens for RFC 8058 email unsubscribe links.

Each token binds ``(tenant_id, user_id, scope, expires_at)`` under an HMAC-SHA256
subkey derived at runtime from the host's ``secret_key`` with a dedicated purpose
string. The derived subkey is never persisted, ``parse`` checks the MAC in constant
time before decoding the payload or touching the database, and verification also
accepts retired keys retained in ``SM_SECRET_KEY_PREVIOUS``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import lru_cache
from typing import Any, Final
from urllib.parse import urlsplit

from simple_module_core.runtime.datetimes import utcnow

from sm_notifications.core import constants
from sm_notifications.core.tenancy import valid_tenant

__all__ = [
    "DEFAULT_PURPOSE",
    "MAX_TOKEN",
    "PREVIOUS_ENV",
    "TokenStatus",
    "UnsubscribeClaims",
    "VerifyResult",
    "host_secret",
    "parse",
    "sign",
    "unsubscribe_link",
    "unsubscribe_url",
    "verify",
]

logger = logging.getLogger(__name__)

DEFAULT_PURPOSE: Final = "sm_notifications:unsubscribe:v1"
PREVIOUS_ENV: Final = "SM_SECRET_KEY_PREVIOUS"
MAX_TOKEN: Final = 2500
"""Upper bound on a signed token; covers worst-case UTF-8 user_id + kind + tenant."""

_warned_no_secret = False


class TokenStatus(StrEnum):
    VALID = "valid"
    EXPIRED = "expired"
    INVALID = "invalid"


@dataclass(frozen=True)
class UnsubscribeClaims:
    tenant_id: str
    user_id: str
    scope: str
    expires_at: int


@dataclass(frozen=True)
class VerifyResult:
    status: TokenStatus
    claims: UnsubscribeClaims | None = None


def _subkey(secret: str, purpose: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), purpose.encode("ascii"), hashlib.sha256).digest()


def _mac(secret: str, payload_b64: str, *, purpose: str) -> str:
    digest = hmac.new(
        _subkey(secret, purpose), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@lru_cache(maxsize=1)
def _dotenv_previous() -> str:
    from simple_module_core.settings.dotenv import find_env_file, parse_dotenv

    return parse_dotenv(find_env_file()).get(PREVIOUS_ENV, "")


@lru_cache(maxsize=8)
def _parse_previous(raw: str) -> tuple[str, ...]:
    if not raw.strip():
        return ()
    if not raw.lstrip().startswith("["):
        return (raw,)
    try:
        values = json.loads(raw)
    except ValueError:
        values = None
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise RuntimeError(
            f"{PREVIOUS_ENV} must be one key or a JSON list of keys (its value is not shown)"
        )
    return tuple(v for v in values if v.strip())


def _previous_secrets() -> tuple[str, ...]:
    raw = os.environ.get(PREVIOUS_ENV)
    return _parse_previous(_dotenv_previous() if raw is None else raw)


def _valid_scope(scope: object) -> bool:
    if not isinstance(scope, str) or not scope:
        return False
    return scope == constants.UNSUBSCRIBE_SCOPE_ALL or len(scope) <= constants.KIND_LEN


def _valid_user_id(user_id: object) -> bool:
    return isinstance(user_id, str) and 0 < len(user_id) <= constants.USER_ID_LEN


def _https_origin(public_base: str) -> str:
    """Normalized HTTPS origin/base URL per RFC 8058 §3.1, or ``""`` if unsuitable."""
    raw = public_base.strip()
    if not raw or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "<>" for c in raw):
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    bad = parsed.scheme != "https" or not parsed.netloc or parsed.username is not None
    if bad or parsed.password is not None or parsed.query or parsed.fragment:
        return ""
    return f"https://{parsed.netloc}{parsed.path.rstrip('/')}"


def sign(
    secret: str,
    *,
    tenant_id: str,
    user_id: str,
    scope: str,
    now: datetime | None = None,
    ttl_seconds: int = constants.UNSUBSCRIBE_TOKEN_TTL_SECONDS,
    purpose: str = DEFAULT_PURPOSE,
) -> str:
    """Mint a signed one-click unsubscribe token for ``(tenant_id, user_id, scope)``."""
    if not secret:
        raise ValueError("an unsubscribe token needs a secret")
    if not valid_tenant(tenant_id):
        raise ValueError("invalid tenant")
    if not _valid_user_id(user_id):
        raise ValueError("invalid user_id")
    if not _valid_scope(scope):
        raise ValueError("invalid unsubscribe scope")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    exp = int((now or utcnow()).timestamp()) + ttl_seconds
    raw = json.dumps(
        {"e": exp, "k": scope, "t": tenant_id, "u": user_id},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    token = f"{payload_b64}.{_mac(secret, payload_b64, purpose=purpose)}"
    if len(token) > MAX_TOKEN:
        raise ValueError("unsubscribe token exceeds maximum length")
    return token


def _decode_claims(payload_b64: str) -> UnsubscribeClaims | None:
    padding = "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(f"{payload_b64}{padding}".encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or set(data) != {"e", "k", "t", "u"}:
        return None
    tenant_id, user_id, scope, exp = data["t"], data["u"], data["k"], data["e"]
    if not (
        valid_tenant(tenant_id)
        and _valid_user_id(user_id)
        and _valid_scope(scope)
        and isinstance(exp, int)
        and not isinstance(exp, bool)
    ):
        return None
    return UnsubscribeClaims(tenant_id=tenant_id, user_id=user_id, scope=scope, expires_at=exp)


def _mac_matches(secret: str, payload_b64: str, mac: str, *, purpose: str) -> bool:
    if hmac.compare_digest(_mac(secret, payload_b64, purpose=purpose), mac):
        return True
    try:
        return any(
            hmac.compare_digest(_mac(key, payload_b64, purpose=purpose), mac)
            for key in _previous_secrets()
        )
    except (RuntimeError, UnicodeEncodeError):
        logger.error("notifications: invalid SM_SECRET_KEY_PREVIOUS; token refused")
        return False


def parse(
    secret: str,
    token: object,
    *,
    now: datetime | None = None,
    purpose: str = DEFAULT_PURPOSE,
) -> VerifyResult:
    """Verify ``token`` without raising. Checks the MAC before decoding JSON."""
    if not secret or not isinstance(token, str) or not token.isascii() or len(token) > MAX_TOKEN:
        return VerifyResult(TokenStatus.INVALID)
    parts = token.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return VerifyResult(TokenStatus.INVALID)
    payload_b64, mac = parts
    if not _mac_matches(secret, payload_b64, mac, purpose=purpose):
        return VerifyResult(TokenStatus.INVALID)
    claims = _decode_claims(payload_b64)
    if claims is None:
        return VerifyResult(TokenStatus.INVALID)
    current_ts = int((now or utcnow()).timestamp())
    if claims.expires_at <= current_ts:
        return VerifyResult(TokenStatus.EXPIRED, claims)
    return VerifyResult(TokenStatus.VALID, claims)


def host_secret(app: Any) -> str:
    """The host's runtime ``secret_key``, or ``""`` when unavailable."""
    try:
        return str(app.state.sm.settings.secret_key or "")
    except AttributeError:
        return ""


def verify(
    app: Any,
    token: str,
    *,
    resolved_tenant: str | None,
    now: datetime | None = None,
    purpose: str = DEFAULT_PURPOSE,
) -> VerifyResult:
    """Verify ``token`` against ``app``'s runtime secret and any host-resolved tenant.

    A tenant mismatch is always ``INVALID`` (even when the token is also expired) so
    a foreign tenant's expired link is never distinguishable from a forged token.
    """
    global _warned_no_secret
    secret = host_secret(app)
    if not secret:
        if not _warned_no_secret:
            _warned_no_secret = True
            logger.error("notifications: no host secret_key; unsubscribe links are refused")
        return VerifyResult(TokenStatus.INVALID)
    result = parse(secret, token, now=now, purpose=purpose)
    if result.claims is None:
        return VerifyResult(TokenStatus.INVALID)
    if resolved_tenant is not None and resolved_tenant != result.claims.tenant_id:
        return VerifyResult(TokenStatus.INVALID)
    if result.status is TokenStatus.EXPIRED:
        return VerifyResult(TokenStatus.EXPIRED)
    return result


def unsubscribe_url(public_base: str, token: str) -> str:
    """Absolute HTTPS one-click unsubscribe URL, or ``""`` if ``public_base`` is unsuitable."""
    base = _https_origin(public_base)
    if not base:
        return ""
    return f"{base}{constants.UNSUBSCRIBE_PREFIX}{token}"


def unsubscribe_link(
    runtime: Any,
    *,
    tenant_id: str,
    user_id: str,
    scope: str,
    now: datetime | None = None,
) -> str | None:
    """Build a signed absolute HTTPS unsubscribe URL for ``runtime``, or ``None`` if unavailable."""
    base = _https_origin(str(getattr(runtime, "public_base_url", "") or ""))
    if not base:
        return None
    secret = str(getattr(runtime, "signing_secret", "") or "")
    if not secret:
        return None
    token = sign(secret, tenant_id=tenant_id, user_id=user_id, scope=scope, now=now)
    return f"{base}{constants.UNSUBSCRIBE_PREFIX}{token}"
