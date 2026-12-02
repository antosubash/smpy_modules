"""Agent registry, role-gated toolsets, attachments, and Pydantic AI runtime."""

from __future__ import annotations

from sm_ai.agents.attachments import (
    ALLOWED_IMAGE_MIME_TYPES,
    DEFAULT_MAX_ATTACHMENT_BYTES,
    DEFAULT_MAX_ATTACHMENTS_PER_TURN,
    AttachmentValidationError,
    resolve_attachments,
)
from sm_ai.agents.registry import (
    AgentRegistry,
    get_agent,
    get_registry,
    is_agent_permitted,
    list_permitted_agents,
    register_agent,
)
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.toolset import PermissionedToolset, ToolPermissionError, ToolPolicy
from sm_ai.agents.types import (
    AgentDefinition,
    AgentErrorCode,
    AgentRuntimeError,
    AiRequestContext,
    AiRunResult,
    ApprovalDecision,
    AttachmentInput,
    CustomEventEmitter,
    ModelTier,
    PendingApprovalItem,
    ThreadStoreProtocol,
)

__all__ = [
    "ALLOWED_IMAGE_MIME_TYPES",
    "DEFAULT_MAX_ATTACHMENTS_PER_TURN",
    "DEFAULT_MAX_ATTACHMENT_BYTES",
    "AgentDefinition",
    "AgentErrorCode",
    "AgentRegistry",
    "AgentRuntimeError",
    "AiRequestContext",
    "AiRunResult",
    "ApprovalDecision",
    "AttachmentInput",
    "AttachmentValidationError",
    "CustomEventEmitter",
    "ModelTier",
    "PendingApprovalItem",
    "PermissionedToolset",
    "ThreadStoreProtocol",
    "ToolPermissionError",
    "ToolPolicy",
    "get_agent",
    "get_registry",
    "is_agent_permitted",
    "list_permitted_agents",
    "register_agent",
    "resolve_attachments",
    "run_agent",
    "stream_agent",
]
