"""A signed form bound to public calendar/event slugs, an original UTC stamp and a locale.

Nine dot-separated parts, with the registration purpose label, keep this distinct from the
ordinary form token. An opaque HMAC tag binds the resolved identity without exposing it;
events resolves the signed public reference again on submit. Old tokens expire.
"""

from __future__ import annotations

import hmac
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sm_records.public_submissions.tokens import TokenError, _mac

__all__ = [
    "RegistrationToken",
    "canonical_reference",
    "preserve_locale",
    "registration_binding",
    "registration_locale",
    "sign_registration",
    "verify_registration",
]

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z", re.ASCII)
_LOCALE = re.compile(r"[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*\Z", re.ASCII)
_STAMP = "%Y%m%dT%H%M%SZ"
MAX_TOKEN = 500


@dataclass(frozen=True)
class RegistrationToken:
    digest: str
    issued: int
    calendar_slug: str
    event_slug: str
    occurrence: str
    locale: str
    binding: str


def preserve_locale(value: str | None) -> str | None:
    """The trimmed locale tag preserving BCP-47 casing (e.g. ``pt-BR``), or ``None``."""
    cleaned = (value or "").strip()
    return cleaned if cleaned and len(cleaned) <= 16 and _LOCALE.fullmatch(cleaned) else None


def registration_locale(value: str | None, default: str) -> str:
    """``preserve_locale(value)`` if valid, else ``default``."""
    return preserve_locale(value) or default


def registration_binding(
    secret: str, tenant: str, type_key: str, event_id: uuid.UUID | str, occurrence_key: str
) -> str:
    """An opaque tag of the immutable reference, so a reused slug cannot redirect a signup."""
    return _mac(secret, "registration-bind", tenant, type_key, event_id, occurrence_key)[:16]


def canonical_reference(calendar: str, event: str, occurrence: str, locale: str) -> None:
    """Reject separators and noncanonical stamps before signing or resolving a reference."""
    for value, maximum, pattern in (
        (calendar, 80, _SLUG),
        (event, 200, _SLUG),
        (locale, 16, _LOCALE),
    ):
        if not isinstance(value, str) or len(value) > maximum or not pattern.fullmatch(value):
            raise ValueError("not a public event reference")
    if not isinstance(occurrence, str) or len(occurrence) > 16:
        raise ValueError("not an occurrence stamp")
    if occurrence:
        parsed = datetime.strptime(occurrence, _STAMP).replace(tzinfo=UTC)
        if parsed.strftime(_STAMP) != occurrence:
            raise ValueError("not the canonical spelling of an instant")


def sign_registration(
    secret: str,
    tenant: str,
    type_key: str,
    digest: str,
    calendar_slug: str,
    event_slug: str,
    occurrence: str,
    locale: str,
    *,
    event_id: uuid.UUID | str,
    occurrence_key: str,
    now: float | None = None,
) -> str:
    canonical_reference(calendar_slug, event_slug, occurrence, locale)
    issued = int(time.time() if now is None else now)
    nonce = secrets.token_hex(8)
    binding = registration_binding(secret, tenant, type_key, event_id, occurrence_key)
    claims = (digest, issued, nonce, calendar_slug, event_slug, occurrence, locale, binding)
    mac = _mac(secret, "registration", tenant, type_key, *claims)
    return ".".join(str(part) for part in (*claims, mac))


def verify_registration(
    secret: str,
    token: str,
    tenant: str,
    type_key: str,
    *,
    min_fill: int,
    max_age: int,
    now: float | None = None,
) -> RegistrationToken:
    """The claims once their shape, MAC and age check out (``TokenError`` otherwise)."""
    parts = (
        token.split(".")
        if isinstance(token, str) and token.isascii() and len(token) <= MAX_TOKEN
        else []
    )
    if len(parts) != 9 or not parts[0].isalnum() or not parts[1].isdigit():
        raise TokenError("malformed registration token")
    digest, issued, _nonce, calendar, event, occurrence, locale, binding, mac = parts
    try:
        canonical_reference(calendar, event, occurrence, locale)
    except ValueError:
        raise TokenError("malformed registration token") from None
    expected = _mac(secret, "registration", tenant, type_key, *parts[:-1])
    if not hmac.compare_digest(expected, mac):
        raise TokenError("registration token does not verify")
    age = (time.time() if now is None else now) - int(issued)
    if age < min_fill:
        raise TokenError("form sent too soon after it was loaded")
    if age > max_age:
        raise TokenError("form token has expired")
    return RegistrationToken(digest, int(issued), calendar, event, occurrence, locale, binding)
