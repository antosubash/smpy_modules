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

For conversational and tool-using agents, register an :class:`AgentDefinition`
with :func:`register_agent` (or invoke :func:`run_agent` / :func:`stream_agent`
directly in background workers) and gate tools with :class:`PermissionedToolset`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sm_ai.agents.registry import get_agent, list_permitted_agents, register_agent
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.toolset import PermissionedToolset, ToolPermissionError, ToolPolicy
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    AiRequestContext,
    AiRunResult,
    ApprovalDecision,
    AttachmentInput,
    CustomEventEmitter,
)
from sm_ai.contracts.call import AiCallError, AiCallResult, AiFailureCode, call
from sm_ai.contracts.errors import (
    AiBaseUrlRefusedError,
    AiError,
    AiKeyUnreadableError,
    AiNotConfiguredError,
)
from sm_ai.contracts.status import AiStatus, status
from sm_ai.core.constants import METER_REQUESTS, SLOT_CHAT, ModelTier
from sm_ai.metering.requests import RequiresAiRequest, consume_requests, resolve_billing_subject
from sm_ai.streaming.tanstack import TanStackEventEncoder
from sm_ai.threads.protocol import (
    MessageRecord,
    PendingApproval,
    PendingToolCall,
    ThreadBusyError,
    ThreadNotFoundError,
    ThreadRecord,
    ThreadStore,
)
from sm_ai.threads.retention import purge_expired_threads

if TYPE_CHECKING:
    from pydantic_ai import Embedder
    from pydantic_ai.models import Model


def resolve_model(
    model_name: str | None = None,
    *,
    tier: ModelTier = SLOT_CHAT,
    max_retries: int | None = None,
) -> Model:
    """A ready chat model built from the host's AI settings.

    ``tier`` selects ``"chat"``, ``"fast"``, or ``"vision"``; unconfigured
    ``"fast"``/``"vision"`` tiers transparently fall back to ``"chat"``.
    ``max_retries=0`` turns off the provider SDK's transport retries: a caller
    that meters each call (``consume_requests``) wants one charge to be at
    most one provider request. ``None`` keeps the SDK default.
    """
    from sm_ai.connections import resolve
    from sm_ai.core import services

    if tier == SLOT_CHAT:
        return resolve.build_chat_model(
            services.current_settings(),
            model_name,
            max_retries=max_retries,
        )
    return resolve.build_chat_model(
        services.current_settings(),
        model_name,
        tier=tier,
        max_retries=max_retries,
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


def billing_subject_for_request(request: object, fallback_tenant_id: str) -> str:
    """Resolve the billing subject for ``request`` (``user:<id>`` in user mode, else tenant).

    Falls back to ``fallback_tenant_id`` when ``simple_module_billing`` is absent
    or cannot resolve a subject for the request.
    """
    from sm_ai.metering.requests import billing_installed

    if billing_installed():
        from sm_billing.contracts import subject_for_request

        try:
            return subject_for_request(request)
        except Exception:
            return fallback_tenant_id
    return fallback_tenant_id


__all__ = [
    "METER_REQUESTS",
    "AgentDefinition",
    "AgentRuntimeError",
    "AiBaseUrlRefusedError",
    "AiCallError",
    "AiCallResult",
    "AiError",
    "AiFailureCode",
    "AiKeyUnreadableError",
    "AiNotConfiguredError",
    "AiRequestContext",
    "AiRunResult",
    "AiStatus",
    "ApprovalDecision",
    "AttachmentInput",
    "CustomEventEmitter",
    "MessageRecord",
    "ModelTier",
    "PendingApproval",
    "PendingToolCall",
    "PermissionedToolset",
    "RequiresAiRequest",
    "TanStackEventEncoder",
    "ThreadBusyError",
    "ThreadNotFoundError",
    "ThreadRecord",
    "ThreadStore",
    "ToolPermissionError",
    "ToolPolicy",
    "billing_subject_for_request",
    "call",
    "consume_requests",
    "embedding_dim",
    "get_agent",
    "list_permitted_agents",
    "purge_expired_threads",
    "register_agent",
    "resolve_billing_subject",
    "resolve_embedder",
    "resolve_model",
    "run_agent",
    "status",
    "stream_agent",
]
