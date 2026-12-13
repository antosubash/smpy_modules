"""Fernet encryption for stored webhook signing secrets, with key rotation (#351).

A copy of ``sm_events.core.crypto`` (a published module must not import a sibling),
pinned by the two "stored-secret crypto" parity families. Signing secrets are
encrypted at rest and decrypted in both web requests and Celery workers (which
build no app): the secret is ``SM_SECRET_KEY`` from the running app's provider,
else the process environment, then the project ``.env``.

Stored formats:

- ``enc:v2:<fernet>`` — written today, under HKDF-SHA256 of the secret with
  this module's own ``info`` (``sm_webhooks:settings``).
- ``enc:v1:<fernet>`` — the 0.0.15 format (SHA-256 of the secret). Still read,
  with one warning, until 0.1.0.
- any other ``enc:`` prefix → WebhooksKeyUnreadableError, never plaintext.
- no prefix → treated as plaintext, warned once until re-saved or sealed.
"""

from __future__ import annotations

import json
import logging
import os
from base64 import urlsafe_b64encode
from collections.abc import Callable
from functools import lru_cache
from hashlib import sha256
from typing import TYPE_CHECKING

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from sm_webhooks.core.constants import PACKAGE
from sm_webhooks.core.errors import WebhooksKeyUnreadableError

if TYPE_CHECKING:
    from simple_module_hosting.config.bootstrap_settings import BootstrapSettings

logger = logging.getLogger(__name__)

ENC_V1 = "enc:v1:"
ENC_V2 = "enc:v2:"
PREVIOUS_ENV = "SM_SECRET_KEY_PREVIOUS"
_INFO = f"{PACKAGE}:settings".encode()

_warned_plaintext: set[str] = set()
_warned_v1: set[str] = set()

_secret_provider: Callable[[], str] | None = None


def set_secret_provider(provider: Callable[[], str]) -> None:
    """Install the live-secret source."""
    global _secret_provider
    _secret_provider = provider


def _current_secret() -> str:
    secret = _secret_provider() if _secret_provider is not None else ""
    secret = secret or os.environ.get("SM_SECRET_KEY", "") or _dotenv_secret()
    if not secret:
        raise RuntimeError(
            "SM_SECRET_KEY is not set — the webhooks module needs it to encrypt signing secrets."
        )
    return secret


@lru_cache(maxsize=1)
def _dotenv_secret() -> str:
    """``SM_SECRET_KEY`` exactly as the host's own bootstrap read sees it."""
    from simple_module_hosting.config.bootstrap_settings import BootstrapSettings

    return explicit_secret(BootstrapSettings())


def explicit_secret(boot: BootstrapSettings) -> str:
    """The secret ``boot`` was actually given, or ``""`` for its placeholder default."""
    return boot.secret_key if "secret_key" in boot.model_fields_set else ""


def previous_secrets() -> tuple[str, ...]:
    """The retired secrets still accepted for decryption, newest first."""
    raw = os.environ.get(PREVIOUS_ENV)
    return _parse_previous(_dotenv_previous() if raw is None else raw)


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


def _v1_key(secret: str) -> bytes:
    return urlsafe_b64encode(sha256(secret.encode()).digest())


def _v2_key(secret: str) -> bytes:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO)
    return urlsafe_b64encode(hkdf.derive(secret.encode()))


@lru_cache(maxsize=16)
def _keys(secrets: tuple[str, ...], version: str) -> MultiFernet:
    derive = _v2_key if version == ENC_V2 else _v1_key
    return MultiFernet([Fernet(derive(secret)) for secret in secrets])


def _unreadable(field: str) -> Exception:
    return WebhooksKeyUnreadableError(field)


def is_encrypted(value: str) -> bool:
    """Whether ``value`` carries an ``enc:`` prefix of any version."""
    return value.startswith("enc:")


def encrypt_value(plain: str) -> str:
    """Encrypt a value for storage, always in the current format."""
    return ENC_V2 + _keys((_current_secret(),), ENC_V2).encrypt(plain.encode()).decode()


def _open(token: str, version: str, field: str) -> str:
    current = _current_secret()
    try:
        return _keys((current,), version).decrypt(token.encode()).decode()
    except InvalidToken:
        pass
    previous = tuple(s for s in dict.fromkeys(previous_secrets()) if s != current)
    if not previous:
        raise _unreadable(field)
    try:
        return _keys(previous, version).decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise _unreadable(field) from exc


def decrypt_value(stored: str, field: str) -> str:
    """Return the plaintext for a stored value (see module docstring)."""
    if not stored:
        return ""
    if stored.startswith(ENC_V2):
        return _open(stored[len(ENC_V2) :], ENC_V2, field)
    if stored.startswith(ENC_V1):
        plain = _open(stored[len(ENC_V1) :], ENC_V1, field)
        if field not in _warned_v1:
            _warned_v1.add(field)
            logger.warning(
                "Webhooks secret %r is stored in the v1 format; run "
                "scripts/reencrypt_secrets.py or rotate the signing secret.",
                field,
            )
        return plain
    if is_encrypted(stored):
        raise _unreadable(field)
    if field not in _warned_plaintext:
        _warned_plaintext.add(field)
        logger.warning(
            "Webhooks secret %r is stored unencrypted; rotate the signing secret to encrypt it.",
            field,
        )
    return stored


def reencrypt_value(stored: str, field: str) -> str | None:
    """``stored`` re-encrypted under the current secret in the current format,
    or ``None`` when it is empty or already that. Plaintext is sealed too; a
    value no key opens raises the unreadable error."""
    if not stored:
        return None
    if stored.startswith(ENC_V2):
        try:
            _keys((_current_secret(),), ENC_V2).decrypt(stored[len(ENC_V2) :].encode())
        except InvalidToken:
            pass
        else:
            return None
    return encrypt_value(decrypt_value(stored, field))
