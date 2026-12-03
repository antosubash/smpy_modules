"""Public contract types for modules registering tools with ``simple_module_chat``."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sm_ai.contracts import AiRequestContext, ToolPolicy

if TYPE_CHECKING:
    from pydantic_ai.toolsets import AbstractToolset


@dataclass(slots=True)
class ChatContext:
    """Per-turn dependency context passed to ``chat.assistant`` tools and instructions."""

    ai_context: AiRequestContext
    current_path: str | None = None
    locale: str = "en"
    providers: tuple[ChatProvider, ...] = ()


@dataclass(frozen=True, slots=True)
class ChatSuggestedPrompt:
    """One starter prompt chip exposed to users who hold ``required_permissions``."""

    id: str
    label: str
    prompt: str
    required_permissions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ChatProvider:
    """Descriptor registered by a module or host app to extend ``chat.assistant``.

    Tool names are automatically prefixed as ``<provider.id>__<tool_name>`` by
    ``CompositeChatToolset`` and wrapped in ``PermissionedToolset`` with a
    fail-closed default policy whenever ``default_policy`` is ``None``.
    """

    id: str
    title: str
    instructions: str | Callable[[ChatContext], str | Awaitable[str]]
    toolset: AbstractToolset[ChatContext] | Callable[[ChatContext], AbstractToolset[ChatContext]]
    policies: Mapping[str, ToolPolicy]
    default_policy: ToolPolicy | None = None
    suggested_prompts: tuple[ChatSuggestedPrompt, ...] = ()
    context_resolver: Callable[[ChatContext, str], Awaitable[str | None]] | None = None
