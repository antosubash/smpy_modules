"""Encryption of the stored SMTP password.

The formats, key derivation and rotation are the framework's
(``simple_module_hosting.auth.sealed_secrets``); this names newsletter's key and messages.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from simple_module_hosting.auth.sealed_secrets import (
    ENC_V1,
    ENC_V2,
    SealedSecrets,
    is_sealed,
    previous_secrets,
)

from sm_newsletter.core.constants import PACKAGE
from sm_newsletter.core.errors import SmtpPasswordUnreadable

if TYPE_CHECKING:
    from sm_newsletter.core.settings import NewsletterSettings

__all__ = [
    "ENC_V1",
    "ENC_V2",
    "decrypt_value",
    "encrypt_value",
    "is_encrypted",
    "previous_secrets",
    "reencrypt_value",
    "sealed",
    "smtp_password",
]

sealed = SealedSecrets(
    PACKAGE,
    label="Newsletter setting",
    fix="run scripts/reencrypt_secrets.py or re-save it through the password endpoint",
    unreadable=lambda _field: SmtpPasswordUnreadable(),
    env_fallback=True,
)

is_encrypted = is_sealed
encrypt_value = sealed.encrypt
decrypt_value = sealed.decrypt
reencrypt_value = sealed.reencrypt


def smtp_password(settings: NewsletterSettings) -> str:
    """The plaintext SMTP password held by ``settings``."""
    return decrypt_value(settings.smtp_password, "smtp_password")
