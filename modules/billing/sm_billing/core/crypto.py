"""Encryption of the stored Stripe secrets.

The formats, key derivation and rotation are the framework's
(``simple_module_hosting.auth.sealed_secrets``); this names billing's key and messages.
"""

from __future__ import annotations

from simple_module_hosting.auth.sealed_secrets import (
    ENC_V1,
    ENC_V2,
    SealedSecrets,
    is_sealed,
    previous_secrets,
)

from sm_billing.core.constants import PACKAGE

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


class BillingKeyUnreadableError(Exception):
    """A stored secret no known key decrypts (``secret_key`` changed)."""

    def __init__(self, field: str) -> None:
        super().__init__(
            f"Billing setting {field!r} cannot be decrypted with the app's secret_key or "
            "any key in SM_SECRET_KEY_PREVIOUS. If the secret was rotated, add the old "
            "key to SM_SECRET_KEY_PREVIOUS (see docs/secret-key-rotation.md), or "
            "re-enter it on /admin/billing/connection."
        )
        self.field = field


sealed = SealedSecrets(
    PACKAGE,
    label="Billing setting",
    fix="run scripts/reencrypt_secrets.py or re-save it on /admin/billing/connection",
    unreadable=BillingKeyUnreadableError,
)

is_encrypted = is_sealed
encrypt_value = sealed.encrypt
decrypt_value = sealed.decrypt
reencrypt_value = sealed.reencrypt
