"""Encryption of the stored VAPID private key.

The formats, key derivation and rotation are the framework's
(``simple_module_hosting.auth.sealed_secrets``); this names notifications's key and messages.
"""

from __future__ import annotations

from simple_module_hosting.auth.sealed_secrets import (
    ENC_V1,
    ENC_V2,
    SealedSecrets,
    is_sealed,
    previous_secrets,
)

from sm_notifications.core.constants import PACKAGE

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


class NotificationsKeyUnreadableError(Exception):
    """A stored notification secret no known key decrypts (``secret_key`` changed)."""

    def __init__(self, field: str) -> None:
        super().__init__(
            f"Notifications setting {field!r} cannot be decrypted with the app's secret_key or "
            "any key in SM_SECRET_KEY_PREVIOUS. If the secret was rotated, add the old "
            "key to SM_SECRET_KEY_PREVIOUS (see docs/secret-key-rotation.md), or "
            "re-enter it on the Settings screen."
        )
        self.field = field


sealed = SealedSecrets(
    PACKAGE,
    label="Notifications setting",
    fix="run scripts/reencrypt_secrets.py or re-save it on the Settings screen",
    unreadable=NotificationsKeyUnreadableError,
)

is_encrypted = is_sealed
encrypt_value = sealed.encrypt
decrypt_value = sealed.decrypt
reencrypt_value = sealed.reencrypt
