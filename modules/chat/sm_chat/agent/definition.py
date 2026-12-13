"""Builds the ``chat.assistant`` ``AgentDefinition`` registered with ``sm_ai``."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import FastAPI
from pydantic_ai import Agent, RunContext
from sm_ai.contracts import AgentDefinition, AiRequestContext

from sm_chat.agent.instructions import build_instructions
from sm_chat.agent.toolset import CompositeChatToolset
from sm_chat.contracts import ChatContext, list_chat_providers
from sm_chat.core import constants
from sm_chat.core.settings import current_settings


def sanitize_current_path(raw: object) -> str | None:
    """Validate an untrusted ``current_path`` hint from ``request_metadata``.

    Accepts only relative paths starting with a single ``/``, no ``//``, no
    scheme, no control characters, and at most ``MAX_CURRENT_PATH_LENGTH`` chars.
    """
    if not isinstance(raw, str):
        return None
    path = raw.strip()
    if not path or len(path) > constants.MAX_CURRENT_PATH_LENGTH:
        return None
    if not path.startswith("/") or path.startswith("//"):
        return None
    if "://" in path or any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        return None
    return path


def sanitize_locale(raw: object) -> str:
    """Normalize an untrusted locale hint to a supported console locale."""
    if not isinstance(raw, str):
        return constants.DEFAULT_LOCALE
    code = raw.strip().lower().split("-", 1)[0].split("_", 1)[0]
    return code if code in constants.SUPPORTED_LOCALES else constants.DEFAULT_LOCALE


def _chat_thread_url(thread_id: str) -> str:
    return f"{constants.MENU_URL}?thread={quote(thread_id, safe='')}"


def build_chat_agent_definition(app: FastAPI) -> AgentDefinition[ChatContext]:
    """Create the app-scoped ``AgentDefinition`` for ``chat.assistant``."""
    agent: Agent[ChatContext, str] = Agent(
        deps_type=ChatContext,
        toolsets=[CompositeChatToolset(app=app)],
    )

    @agent.instructions
    async def _instructions(ctx: RunContext[ChatContext]) -> str:
        return await build_instructions(app, ctx)

    def _deps_factory(ai_ctx: AiRequestContext) -> ChatContext:
        metadata = ai_ctx.request_metadata or {}
        return ChatContext(
            ai_context=ai_ctx,
            current_path=sanitize_current_path(metadata.get("current_path")),
            locale=sanitize_locale(metadata.get("locale")),
            providers=list_chat_providers(app),
        )

    settings = current_settings(app)
    return AgentDefinition(
        id=constants.AGENT_ID,
        title=constants.AGENT_TITLE,
        agent=agent,
        deps_factory=_deps_factory,
        tier=constants.AGENT_TIER,
        required_permissions=(constants.PERM_USE,),
        max_requests=settings.max_requests,
        max_tokens=settings.max_tokens,
        thread_url=_chat_thread_url,
    )
