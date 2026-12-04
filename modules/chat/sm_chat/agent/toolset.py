"""Composite toolset that namespaces and fail-closed-gates all ``ChatProvider`` toolsets."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from fastapi import FastAPI
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool
from sm_ai.contracts import AiRequestContext, PermissionedToolset, ToolPermissionError, ToolPolicy

from sm_chat.contracts import ChatContext, ChatProvider, list_chat_providers

TOOL_NAMESPACE_SEP = "__"


@dataclass(frozen=True, slots=True)
class _DenyAllPolicy(ToolPolicy):
    """Fail-closed fallback policy denying every unlisted tool, even for superusers."""

    def is_allowed(self, context: AiRequestContext) -> bool:
        return False


_DENY_ALL = _DenyAllPolicy()


def provider_has_permitted_tools(provider: ChatProvider, ai_ctx: AiRequestContext) -> bool:
    """Return True when ``ai_ctx`` is permitted to invoke at least one tool of ``provider``."""
    if any(policy.is_allowed(ai_ctx) for policy in provider.policies.values()):
        return True
    return provider.default_policy is not None and provider.default_policy.is_allowed(ai_ctx)


def _wrap_provider(
    provider: ChatProvider,
    chat_ctx: ChatContext,
) -> PermissionedToolset[ChatContext]:
    raw_toolset = provider.toolset(chat_ctx) if callable(provider.toolset) else provider.toolset
    return PermissionedToolset(
        wrapped=raw_toolset,
        policies=provider.policies,
        context=lambda rc: rc.deps.ai_context,
        default_policy=provider.default_policy
        if provider.default_policy is not None
        else _DENY_ALL,
    )


def _resolve_providers(app: FastAPI, chat_ctx: ChatContext) -> tuple[ChatProvider, ...]:
    return chat_ctx.providers or list_chat_providers(app)


@dataclass
class CompositeChatToolset(AbstractToolset[ChatContext]):
    """Exposes every registered ``ChatProvider``'s permitted tools under ``<id>__<tool>``."""

    app: FastAPI

    @property
    def id(self) -> str:
        return "sm_chat.composite"

    async def get_tools(self, ctx: RunContext[ChatContext]) -> dict[str, ToolsetTool[ChatContext]]:
        combined: dict[str, ToolsetTool[ChatContext]] = {}
        for provider in _resolve_providers(self.app, ctx.deps):
            wrapped = _wrap_provider(provider, ctx.deps)
            tools = await wrapped.get_tools(ctx)
            for tool_name, tool in tools.items():
                prefixed = f"{provider.id}{TOOL_NAMESPACE_SEP}{tool_name}"
                combined[prefixed] = replace(
                    tool,
                    toolset=self,
                    tool_def=replace(tool.tool_def, name=prefixed),
                )
        return combined

    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, Any],
        ctx: RunContext[ChatContext],
        tool: ToolsetTool[ChatContext],
    ) -> Any:
        if TOOL_NAMESPACE_SEP not in name:
            raise ToolPermissionError(f"Unknown chat tool {name!r}.")
        provider_id, original_name = name.split(TOOL_NAMESPACE_SEP, 1)
        provider = next(
            (p for p in _resolve_providers(self.app, ctx.deps) if p.id == provider_id),
            None,
        )
        if provider is None:
            raise ToolPermissionError(f"Unknown chat provider {provider_id!r}.")
        wrapped = _wrap_provider(provider, ctx.deps)
        inner_ctx = replace(ctx, tool_name=original_name)
        inner_tool = replace(
            tool,
            toolset=wrapped,
            tool_def=replace(tool.tool_def, name=original_name),
        )
        return await wrapped.call_tool(original_name, tool_args, inner_ctx, inner_tool)
