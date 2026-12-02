"""One metered provider request; prompts and output types stay with the consumer."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from sm_ai.contracts.errors import AiError
from sm_ai.core.constants import SLOT_CHAT, ModelTier

if TYPE_CHECKING:
    from pydantic_ai import BinaryContent
    from pydantic_ai.models import Model

AiFailureCode = Literal["ai_not_configured", "quota_exceeded", "invalid_output", "ai_error"]
_NOT_CHARGED = object()


class AiCallError(AiError):
    """Stable failure code; provider details remain only on ``__cause__``."""

    def __init__(self, code: AiFailureCode) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class AiCallResult[Output]:
    output: Output
    model_name: str


async def call[Output](
    instruction: str,
    output_type: type[Output],
    *,
    images: Sequence[BinaryContent] = (),
    temperature: float | None = None,
    tier: ModelTier = SLOT_CHAT,
    model: Model | None = None,
    tenant_id: str | None = None,
    idempotency_key: str | None = None,
    source: str | None = None,
    billing_subject: str | None = None,
    session_factory: Any = None,
    request_charge: object = _NOT_CHARGED,
) -> AiCallResult[Output]:
    """Resolve, meter and execute at most one provider request, with no retries.

    Workers pass ``tenant_id`` (the billing subject), ``idempotency_key`` and
    ``source``; their charge is retained on provider failure. Like
    ``consume_requests``, a replay is free, so workers must claim execution
    themselves to prevent duplicate provider calls.

    Routes pass the result of ``charge=RequiresAiRequest()`` as
    ``request_charge=charge`` (including ``None`` without billing). That
    dependency owns charging, HTTP quota/refund and idempotency semantics.
    Let ``AiCallError`` escape the handler to preserve refunds.

    ``model`` is for consumers that must resolve before claiming execution;
    it MUST come from ``resolve_model(max_retries=0)``. Otherwise this helper
    resolves it. Images are explicit ``BinaryContent`` with the caller's MIME
    type; the consumer owns authorization and privacy checks.
    """
    from httpx import HTTPError as HttpError
    from httpx2 import HTTPError as Http2Error
    from pydantic_ai import Agent
    from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
    from pydantic_ai.settings import ModelSettings
    from pydantic_ai.usage import RunUsage, UsageLimits
    from simple_module_db.models.listeners import current_tenant_id

    from sm_ai import contracts
    from sm_ai.connections import resolve
    from sm_ai.core import services
    from sm_ai.core.tenancy import DEFAULT_TENANT
    from sm_ai.usage.logger import record_usage

    in_request = request_charge is not _NOT_CHARGED
    if in_request:
        if any(value is not None for value in (tenant_id, idempotency_key, session_factory)):
            raise ValueError("request_charge cannot be combined with worker metering")
    elif not tenant_id or not idempotency_key or not source:
        raise ValueError("worker calls require tenant_id, idempotency_key and source")

    eff_source = source or "contracts:call"
    # Per-user billing passes "user:<id>" as tenant_id (the billing subject);
    # keep the event's data tenant_id on the bound/default tenant while
    # preserving billing_subject accurately.
    if tenant_id is not None and tenant_id.startswith("user:"):
        data_tenant_id: str | None = current_tenant_id.get() or DEFAULT_TENANT
        eff_billing_subject: str | None = billing_subject or tenant_id
    elif in_request:
        data_tenant_id = None
        raw_subject = getattr(request_charge, "subject", None)
        eff_billing_subject = billing_subject or (str(raw_subject) if raw_subject else None)
    else:
        data_tenant_id = tenant_id
        eff_billing_subject = billing_subject or tenant_id

    async def _log(
        outcome: str,
        *,
        model_name: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: int = 0,
    ) -> None:
        await record_usage(
            source=eff_source,
            tier=tier,
            model_name=model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            outcome=outcome,
            tenant_id=data_tenant_id,
            billing_subject=eff_billing_subject,
            session_factory=session_factory,
        )

    try:
        if model is None:
            model = (
                contracts.resolve_model(max_retries=0)
                if tier == SLOT_CHAT
                else resolve.build_chat_model(services.current_settings(), tier=tier, max_retries=0)
            )
    except AiError as exc:
        await _log("ai_not_configured")
        raise AiCallError("ai_not_configured") from exc
    if not in_request:
        # Validated above; these assertions narrow the optional arguments.
        assert tenant_id is not None and idempotency_key is not None and source is not None
        admitted = await contracts.consume_requests(
            tenant_id,
            idempotency_key=idempotency_key,
            source=source,
            session_factory=session_factory,
        )
        if not admitted:
            await _log("quota_exceeded", model_name=model.model_name)
            raise AiCallError("quota_exceeded")
    agent = Agent(model, output_type=output_type, retries=0)
    settings: ModelSettings | None = None
    if temperature is not None:
        settings = {"temperature": temperature}
    run_usage = RunUsage()
    started = time.monotonic()
    try:
        result = await agent.run(
            [instruction, *images],
            model_settings=settings,
            usage=run_usage,
            usage_limits=UsageLimits(request_limit=1),
        )
    except asyncio.CancelledError:
        await _log(
            "cancelled",
            model_name=model.model_name,
            input_tokens=run_usage.input_tokens,
            output_tokens=run_usage.output_tokens,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        raise
    except UnexpectedModelBehavior as exc:
        await _log(
            "invalid_output",
            model_name=model.model_name,
            input_tokens=run_usage.input_tokens,
            output_tokens=run_usage.output_tokens,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        raise AiCallError("invalid_output") from exc
    except (ModelAPIError, HttpError, Http2Error, TimeoutError) as exc:
        await _log(
            "ai_error",
            model_name=model.model_name,
            input_tokens=run_usage.input_tokens,
            output_tokens=run_usage.output_tokens,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        raise AiCallError("ai_error") from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    raw_usage = getattr(result, "usage", None)
    usage = raw_usage() if callable(raw_usage) else raw_usage
    await _log(
        "ok",
        model_name=model.model_name,
        input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
        output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
        latency_ms=latency_ms,
    )
    return AiCallResult(result.output, model.model_name)
