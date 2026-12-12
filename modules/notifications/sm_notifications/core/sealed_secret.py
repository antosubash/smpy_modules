"""Seal notification secrets on supported settings writes, without changing held values."""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, PlainSerializer

from sm_notifications.core import crypto


def seal_secret(value: str | None) -> str:
    """Dump plaintext encrypted; preserve empty values and any ``enc:`` prefix."""
    text = (value or "").strip()
    if not text or crypto.is_encrypted(text) or not crypto.has_secret_provider():
        return text
    return crypto.encrypt_value(text)


SealedSecret = Annotated[
    str | None,
    AfterValidator(lambda value: value or ""),
    PlainSerializer(seal_secret, return_type=str),
]
"""Nullable string selects the framework's JSON validated-dump storage path.

A nullable clear reads as ``""``; a new nonempty plaintext write stores
``enc:v2:`` under the running app's secret.
"""
