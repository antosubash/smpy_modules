"""Public surface for consuming modules.

    from sm_ai.contracts import RequiresAiRequest, resolve_model, resolve_embedder, embedding_dim

    @router.post("/summarise", dependencies=[RequiresAiRequest()])
    async def summarise(...):
        agent = Agent(instructions=..., output_type=MySchema)
        result = await agent.run(text, model=resolve_model())

``RequiresAiRequest`` charges the ``ai.requests`` meter when billing is
installed and is a no-op otherwise (see ``sm_ai.metering.requests``). Code that runs
outside a request (a Celery task) calls ``await consume_requests(tenant_id,
idempotency_key=..., source=...)`` before each model call instead.

``status()`` exposes local slot booleans; ``call()`` runs one metered request
with stable ``AiCallError.code`` failures (see docs/single-call.md).

The base module resolves *connections*; consumers own *behaviour* —
temperature, prompts, retries and streaming belong on the consumer's Agent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sm_ai.contracts.call import AiCallError, AiCallResult, AiFailureCode, call
from sm_ai.contracts.errors import (
    AiBaseUrlRefusedError,
    AiError,
    AiKeyUnreadableError,
    AiNotConfiguredError,
)
from sm_ai.contracts.status import AiStatus, status
from sm_ai.core.constants import METER_REQUESTS
from sm_ai.metering.requests import RequiresAiRequest, consume_requests

if TYPE_CHECKING:
    from pydantic_ai import Embedder
    from pydantic_ai.models import Model


def resolve_model(model_name: str | None = None, *, max_retries: int | None = None) -> Model:
    """A ready chat model built from the host's AI settings.

    ``max_retries=0`` turns off the provider SDK's transport retries: a caller
    that meters each call (``consume_requests``) wants one charge to be at
    most one provider request. ``None`` keeps the SDK default.
    """
    from sm_ai.connections import resolve
    from sm_ai.core import services

    return resolve.build_chat_model(
        services.current_settings(), model_name, max_retries=max_retries
    )


def resolve_embedder() -> Embedder:
    """A ready ``Embedder`` built from the host's AI settings."""
    from sm_ai.connections import resolve
    from sm_ai.core import services

    return resolve.build_embedder(services.current_settings())


def embedding_dim() -> int:
    """The configured embedding vector width (vector stores need it)."""
    from sm_ai.core import services

    dim = services.current_settings().embedding_dim
    if dim <= 0:
        raise AiNotConfiguredError("embedding_dim", "Set the vector width in AI settings.")
    return dim


__all__ = [
    "METER_REQUESTS",
    "AiBaseUrlRefusedError",
    "AiCallError",
    "AiCallResult",
    "AiError",
    "AiFailureCode",
    "AiKeyUnreadableError",
    "AiNotConfiguredError",
    "AiStatus",
    "RequiresAiRequest",
    "call",
    "consume_requests",
    "embedding_dim",
    "resolve_embedder",
    "resolve_model",
    "status",
]
