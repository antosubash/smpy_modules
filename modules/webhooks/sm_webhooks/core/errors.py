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


_CONFLICT_VALIDATION_CODES = frozenset({"endpoint_disabled", "enqueue_failed"})


def register_exception_handlers(app: object) -> None:
    """Translate ``sm_webhooks`` domain errors into consistent HTTP responses."""
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    from sm_webhooks.core import constants

    if not isinstance(app, FastAPI):
        return

    @app.exception_handler(WebhookNotFoundError)
    async def _not_found(_request: Request, _exc: WebhookNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": constants.NOT_FOUND_DETAIL})

    @app.exception_handler(WebhookValidationError)
    async def _validation(_request: Request, exc: WebhookValidationError) -> JSONResponse:
        status = 409 if exc.code in _CONFLICT_VALIDATION_CODES else 422
        return JSONResponse(
            status_code=status,
            content={"detail": {"message": str(exc), "code": exc.code}},
        )

    @app.exception_handler(WebhookDeliveryNotRedeliverableError)
    async def _not_redeliverable(
        _request: Request, exc: WebhookDeliveryNotRedeliverableError
    ) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})
