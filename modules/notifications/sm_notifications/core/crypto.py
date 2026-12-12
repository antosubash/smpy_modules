"""Fernet encryption for stored notification secrets (VAPID private key), with key rotation.

Follows the same ``enc:v2:<fernet>`` HKDF-SHA256 pattern as ``sm_billing.core.crypto``:
the encryption key is derived from the running app's ``secret_key`` with a dedicated
module info string (``sm_notifications:settings``), and decryption falls back to retired
keys in ``SM_SECRET_KEY_PREVIOUS``.
"""

from __future__ import annotations

import logging
from base64 import urlsafe_b64encode
from collections.abc import Callable
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from sm_notifications.core.constants import PACKAGE
from sm_notifications.core.tokens import _previous_secrets

logger = logging.getLogger(__name__)

ENC_V2 = "enc:v2:"
_INFO = f"{PACKAGE}:settings".encode()

_warned_plaintext: set[str] = set()
_secret_provider: Callable[[], str] | None = None
_attached: tuple[Callable[[], str], Callable[[], bool]] | None = None


class NotificationsKeyUnreadableError(Exception):
    """A stored secret no known key decrypts (``secret_key`` changed)."""

    def __init__(self, field: str) -> None:
        super().__init__(
            f"Notifications setting {field!r} cannot be decrypted with the app's secret_key "
            "or any key in SM_SECRET_KEY_PREVIOUS. Add the old key to SM_SECRET_KEY_PREVIOUS "
            "(see docs/secret-key-rotation.md) or re-enter the VAPID private key in Settings."
        )
        self.field = field


def set_secret_provider(provider: Callable[[], str] | None) -> None:
    """Install (or clear, in tests) the live-secret source."""
    global _secret_provider, _attached
    _secret_provider = provider
    _attached = None


def attach_app(provider: Callable[[], str], alive: Callable[[], bool]) -> None:
    """Install ``provider`` as the secret source of the app ``alive`` watches."""
    global _secret_provider, _attached
    _secret_provider = provider
    _attached = (provider, alive)


def has_secret_provider() -> bool:
    """Whether a live app or script is attached to supply the secret."""
    if _secret_provider is None:
        return False
    if _attached is not None and _attached[0] is _secret_provider:
        return _attached[1]()
    return True


def _current_secret(explicit: str = "") -> str:
    secret = explicit or (_secret_provider() if _secret_provider is not None else "")
    if not secret:
        raise RuntimeError(
            "The app has no secret_key — the notifications module needs it to encrypt "
            "stored VAPID secrets."
        )
    return secret


@lru_cache(maxsize=16)
def _fernet_v2(secret: str) -> Fernet:
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=_INFO,
    ).derive(secret.encode("utf-8"))
    return Fernet(urlsafe_b64encode(derived))


def is_encrypted(value: str) -> bool:
    """Whether ``value`` already carries an ``enc:`` envelope prefix."""
    return value.startswith("enc:")


def encrypt_value(plaintext: str, *, secret: str = "") -> str:
    """Encrypt ``plaintext`` into ``enc:v2:<fernet>`` under the current secret."""
    if not plaintext:
        return ""
    if is_encrypted(plaintext):
        return plaintext
    token = _fernet_v2(_current_secret(secret)).encrypt(plaintext.encode("utf-8"))
    return f"{ENC_V2}{token.decode('ascii')}"


def decrypt_value(stored: str, *, field: str = "vapid_private_key", secret: str = "") -> str:
    """Decrypt ``enc:v2:...`` (current then retired keys) or return plaintext with warning."""
    text = (stored or "").strip()
    if not text:
        return ""
    if not is_encrypted(text):
        if field not in _warned_plaintext:
            _warned_plaintext.add(field)
            logger.warning(
                "notifications: setting %r is stored in plaintext; re-save it to seal", field
            )
        return text
    if not text.startswith(ENC_V2):
        raise NotificationsKeyUnreadableError(field)
    payload = text[len(ENC_V2) :].encode("ascii")
    current = _current_secret(secret)
    try:
        return _fernet_v2(current).decrypt(payload).decode("utf-8")
    except InvalidToken:
        pass
    retired = _previous_secrets()
    if retired:
        ring = MultiFernet([_fernet_v2(k) for k in retired])
        try:
            return ring.decrypt(payload).decode("utf-8")
        except InvalidToken:
            pass
    raise NotificationsKeyUnreadableError(field)


def reset_warnings() -> None:
    """Clear per-process plaintext warning state (tests only)."""
    _warned_plaintext.clear()
