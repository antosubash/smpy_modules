"""Signing secret generation and sealing helpers for ``sm_webhooks``."""

from __future__ import annotations

import secrets
from typing import Annotated

from pydantic import AfterValidator, PlainSerializer

from sm_webhooks.core import constants, crypto


def generate_signing_secret() -> str:
    """Generate a high-entropy webhook signing secret with the ``whsec_`` prefix."""
    return f"{constants.SECRET_PREFIX}{secrets.token_urlsafe(32)}"


def seal_secret(value: str | None) -> str:
    """Encrypt a plaintext secret; preserve empty values and existing ``enc:`` values."""
    text = (value or "").strip()
    if not text or crypto.is_encrypted(text):
        return text
    return crypto.encrypt_value(text)


def unseal_secret(stored: str | None, *, field: str = "signing_secret") -> str:
    """Decrypt a stored signing secret; empty stays empty."""
    if not stored:
        return ""
    return crypto.decrypt_value(stored, field)


SealedSecret = Annotated[
    str | None,
    AfterValidator(lambda value: value or ""),
    PlainSerializer(seal_secret, return_type=str),
]
