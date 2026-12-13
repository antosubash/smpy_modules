"""Domain errors for ``sm_webhooks``."""

from __future__ import annotations


class WebhooksKeyUnreadableError(Exception):
    """A stored webhook signing secret cannot be decrypted with any known key."""

    def __init__(self, field: str) -> None:
        super().__init__(
            f"Webhooks secret {field!r} cannot be decrypted with SM_SECRET_KEY or "
            "any key in SM_SECRET_KEY_PREVIOUS. If the secret was rotated, add the old "
            "key to SM_SECRET_KEY_PREVIOUS (see docs/secret-key-rotation.md), or "
            "rotate the webhook signing secret."
        )
        self.field = field


class WebhookNotFoundError(LookupError):
    """An endpoint or delivery was not found in the current tenant."""


class WebhookValidationError(ValueError):
    """An invalid endpoint or payload configuration."""

    def __init__(self, message: str, *, code: str = "validation_error") -> None:
        super().__init__(message)
        self.code = code


class WebhookDeliveryNotRedeliverableError(ValueError):
    """A delivery cannot be redelivered (e.g. still pending or already delivered)."""
