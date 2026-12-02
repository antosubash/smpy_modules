"""Permission-, role-, and approval-gated Pydantic AI toolset wrapper."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic_ai import ApprovalRequired, RunContext
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset
from simple_module_core.access.permissions import grants

from sm_ai.agents.types import AiRequestContext

DepsT = TypeVar("DepsT")


class ToolPermissionError(PermissionError):
    """Raised when a tool call is attempted without required permission or role."""


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    """Authorization and HITL approval policy for a single tool.

    ``permissions`` uses AND semantics (all required permissions must be present).
    ``roles`` uses OR semantics when non-empty (at least one role must match).
    """

    permissions: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    requires_approval: bool = False
    approval_metadata: dict[str, Any] = field(default_factory=dict)

    def is_allowed(self, context: AiRequestContext) -> bool:
        if self.permissions and not all(
            grants(context.permissions, perm) for perm in self.permissions
        ):
            return False
        return not (self.roles and not any(role in context.roles for role in self.roles))


_OPEN_POLICY = ToolPolicy()


@dataclass
class PermissionedToolset(WrapperToolset[DepsT]):
    """Filters unauthorized tools before the LLM sees them and re-checks on execution.

    When a tool's policy has ``requires_approval=True`` and ``ctx.tool_call_approved``
    is False, raises Pydantic AI's ``ApprovalRequired`` so the run pauses safely.
    """

    wrapped: AbstractToolset[DepsT]
    policies: Mapping[str, ToolPolicy]
    context: AiRequestContext | Callable[[RunContext[DepsT]], AiRequestContext]
    default_policy: ToolPolicy | None = None

    def _resolve_context(self, ctx: RunContext[DepsT]) -> AiRequestContext:
        if callable(self.context):
            return self.context(ctx)
        return self.context

    def _policy_for(self, name: str) -> ToolPolicy:
        policy = self.policies.get(name)
        if policy is not None:
            return policy
        return self.default_policy if self.default_policy is not None else _OPEN_POLICY

    async def get_tools(self, ctx: RunContext[DepsT]) -> dict[str, ToolsetTool[DepsT]]:
        tools = await super().get_tools(ctx)
        req_ctx = self._resolve_context(ctx)
        return {
            name: tool
            for name, tool in tools.items()
            if self._policy_for(name).is_allowed(req_ctx)
        }

    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, Any],
        ctx: RunContext[DepsT],
        tool: ToolsetTool[DepsT],
    ) -> Any:
        req_ctx = self._resolve_context(ctx)
        policy = self._policy_for(name)
        if not policy.is_allowed(req_ctx):
            raise ToolPermissionError(f"Tool {name!r} is not permitted for this user.")
        if policy.requires_approval and not ctx.tool_call_approved:
            metadata = dict(policy.approval_metadata) if policy.approval_metadata else None
            raise ApprovalRequired(metadata=metadata)
        return await super().call_tool(name, tool_args, ctx, tool)
