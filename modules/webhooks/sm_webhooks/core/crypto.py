"""Encryption of the stored webhook signing secrets.

The formats, key derivation and rotation are the framework's
(``simple_module_hosting.auth.sealed_secrets``); this names webhooks's key and messages.
"""

from __future__ import annotations

from simple_module_hosting.auth.sealed_secrets import (
    ENC_V1,
    ENC_V2,
    SealedSecrets,
    is_sealed,
    previous_secrets,
)

from sm_webhooks.core.constants import PACKAGE
from sm_webhooks.core.errors import WebhooksKeyUnreadableError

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
    label="Webhooks secret",
    fix="run scripts/reencrypt_secrets.py or rotate the signing secret",
    unreadable=WebhooksKeyUnreadableError,
    env_fallback=True,
)

is_encrypted = is_sealed
encrypt_value = sealed.encrypt
decrypt_value = sealed.decrypt
reencrypt_value = sealed.reencrypt
