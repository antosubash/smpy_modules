"""Encryption of the stored provider keys.

The formats, key derivation and rotation are the framework's
(``simple_module_hosting.auth.sealed_secrets``); this names ai's key and messages.
"""

from __future__ import annotations

from simple_module_hosting.auth.sealed_secrets import (
    ENC_V1,
    ENC_V2,
    SealedSecrets,
    is_sealed,
    previous_secrets,
)

from sm_ai.contracts.errors import AiKeyUnreadableError
from sm_ai.core.constants import PACKAGE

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
    label="AI setting",
    fix="run scripts/reencrypt_secrets.py or re-save it via the AI settings page",
    unreadable=AiKeyUnreadableError,
    env_fallback=True,
)

is_encrypted = is_sealed
encrypt_value = sealed.encrypt
decrypt_value = sealed.decrypt
reencrypt_value = sealed.reencrypt
