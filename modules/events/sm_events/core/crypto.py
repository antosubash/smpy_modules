"""Encryption of the stored subscription address: a calendar link can carry a bearer token.

The formats, key derivation and rotation are the framework's
(``simple_module_hosting.auth.sealed_secrets``); this names events's key and messages.
"""

from __future__ import annotations

from simple_module_hosting.auth.sealed_secrets import (
    ENC_V1,
    ENC_V2,
    SealedSecrets,
    is_sealed,
    previous_secrets,
)

from sm_events.core.constants import PACKAGE
from sm_events.core.errors_subscriptions import SecretUnreadable

__all__ = [
    "ENC_V1",
    "ENC_V2",
    "decrypt_value",
    "encrypt_value",
    "is_encrypted",
    "previous_secrets",
    "reencrypt_value",
    "sealed",
]

sealed = SealedSecrets(
    PACKAGE,
    label="Events secret",
    fix="run scripts/reencrypt_secrets.py or re-enter the subscription URL",
    unreadable=lambda _field: SecretUnreadable(),
    env_fallback=True,
)

is_encrypted = is_sealed
encrypt_value = sealed.encrypt
decrypt_value = sealed.decrypt
reencrypt_value = sealed.reencrypt
