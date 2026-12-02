"""In-handler turn metering for conversational agent runs.

Unlike :func:`sm_ai.metering.requests.RequiresAiRequest` (a FastAPI dependency
that charges unconditionally before the handler runs), conversational turns
must charge 1 ``ai.requests`` unit only for **new user turns** and 0 units for
verified HITL approval resumes. A setup or provider error before any SSE chunk
is streamed refunds the charge.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse

from sm_ai.core import constants
from sm_ai.metering.requests import billing_installed

logger = logging.getLogger(__name__)

# Matches sm_billing.metering.validate.KEY_MAX (128 - len(":refund")) and SOURCE_MAX.
_KEY_MAX = 121
_SOURCE_MAX = 64
_REFUND_SUFFIX = ":refund"
_ADJUST_PREFIX = "adjust:"


class TurnMeteringError(Exception):
    """HTTP-ready billing rejection preserving billing's 400/402/409 envelopes."""

    def __init__(self, status_code: int, body: dict[str, Any]) -> None:
        super().__init__(str(body.get("detail", "billing_error")))
        self.status_code = status_code
        self.body = body

    def to_response(self) -> JSONResponse:
        return JSONResponse(self.body, status_code=self.status_code)


@dataclass
class TurnCharge:
    """Handle for one charged (or unmetered/free-resume) agent turn."""

    charged: bool = False
    usage: Any = None
    subject: str = ""
    meter: str = constants.METER_REQUESTS
    key: str = ""
    _refunded: bool = False

    async def refund(self) -> bool:
        """Reverse the charge if it has not been refunded yet; never raises."""
        if not self.charged or self._refunded or self.usage is None:
            return False
        self._refunded = True
        try:
            return bool(await self.usage.refund(self.subject, self.meter, self.key))
        except Exception:
            logger.exception(
                "ai turn metering: refund failed subject=%s meter=%s",
                self.subject,
                self.meter,
            )
            return False


def _idempotency_key(request: Request) -> str:
    supplied = request.headers.get(constants.IDEMPOTENCY_HEADER)
    if supplied is None:
        return f"turn:{uuid4().hex}"
    key = supplied.strip()
    if (
        not 0 < len(key) <= _KEY_MAX
        or key.endswith(_REFUND_SUFFIX)
        or key.startswith(_ADJUST_PREFIX)
    ):
        raise TurnMeteringError(400, {"detail": "invalid_idempotency_key"})
    return key


def _source(request: Request) -> str:
    route = request.scope.get("route")
    return (getattr(route, "path", None) or request.url.path)[:_SOURCE_MAX] or "/"


def _resolve_subject(request: Request, fallback_tenant_id: str) -> str:
    if billing_installed():
        from sm_billing.contracts import subject_for_request

        try:
            return subject_for_request(request)
        except Exception:
            return fallback_tenant_id
    return fallback_tenant_id


def _exceeded_body(meter: str, outcome: Any) -> dict[str, Any]:
    period_end = getattr(outcome, "period_end", None)
    resets_at = period_end.isoformat() if period_end is not None else None
    return {
        "detail": "quota_exceeded",
        "meter": meter,
        "limit": getattr(outcome, "limit", 0),
        "used": getattr(outcome, "used", 0),
        "requested": getattr(outcome, "requested", 1),
        "resets_at": resets_at,
    }


async def charge_turn(
    request: Request,
    *,
    tenant_id: str,
    is_resume: bool = False,
    qty: int = 1,
) -> TurnCharge:
    """Charge ``qty`` ``ai.requests`` units for a new turn; no-op on resume or no billing.

    Preserves billing's 402 ``quota_exceeded`` and 409 ``idempotency_*`` JSON
    envelopes. Call :meth:`TurnCharge.refund` if setup or the provider fails
    before any SSE output is streamed.
    """
    if is_resume:
        return TurnCharge(charged=False)

    usage = getattr(request.app.state, constants.BILLING_USAGE_ATTR, None)
    if usage is None:
        return TurnCharge(charged=False)

    subject = _resolve_subject(request, tenant_id)
    key = _idempotency_key(request)
    meter = constants.METER_REQUESTS

    try:
        outcome = await usage.consume(subject, meter, qty, key, source=_source(request))
    except Exception as exc:
        if type(exc).__name__ == "IdempotencyConflict":
            raise TurnMeteringError(409, {"detail": "idempotency_conflict"}) from exc
        raise

    if billing_installed():
        from sm_billing.contracts.metering import Exceeded, Refunded

        if isinstance(outcome, Exceeded):
            raise TurnMeteringError(402, _exceeded_body(meter, outcome))
        if isinstance(outcome, Refunded):
            raise TurnMeteringError(409, {"detail": "idempotency_key_spent"})

    outcome_name = type(outcome).__name__
    if outcome_name == "Exceeded":
        raise TurnMeteringError(402, _exceeded_body(meter, outcome))
    if outcome_name == "Refunded" or not getattr(outcome, "ok", False):
        raise TurnMeteringError(409, {"detail": "idempotency_key_spent"})
    if getattr(outcome, "replayed", False):
        raise TurnMeteringError(409, {"detail": "idempotency_replay"})

    return TurnCharge(charged=True, usage=usage, subject=subject, meter=meter, key=key)
