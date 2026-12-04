"""Single combined ``@agent.instructions`` builder for ``chat.assistant``.

vLLM / Qwen3 chat templates reject multiple system messages, so every rule,
workspace override, provider instruction block, and resolved page context is
joined into one instruction string per turn.
"""

from __future__ import annotations

import inspect
import logging

from fastapi import FastAPI
from pydantic_ai import RunContext

from sm_chat.agent.toolset import provider_has_permitted_tools
from sm_chat.contracts import ChatContext, ChatProvider
from sm_chat.core.settings import current_settings

logger = logging.getLogger(__name__)

_BASE_RULES = (
    "You are the Workspace Assistant for signed-in console users.\n"
    "- Answer questions using the available tools. Never fabricate IDs, metrics, counts, "
    "URLs, or records.\n"
    "- When referencing workspace items, include clickable relative markdown links to their "
    "admin screens when returned by tools.\n"
    "- Draft-creating tools only create drafts and require explicit user approval; never "
    "claim to have published, deleted, or sent content.\n"
    "- Respect privacy boundaries: only work with editorial, operational, and aggregate "
    "data exposed by your tools.\n"
    "- If a user asks about something no available tool covers, explain plainly what you "
    "can help with instead."
)


async def _resolve_provider_instructions(provider: ChatProvider, ctx: ChatContext) -> str:
    raw = provider.instructions
    if callable(raw):
        result = raw(ctx)
        if inspect.isawaitable(result):
            result = await result
        return str(result).strip()
    return raw.strip()


async def build_instructions(app: FastAPI, run_ctx: RunContext[ChatContext]) -> str:
    """Build the single system prompt string for one ``chat.assistant`` turn."""
    chat_ctx = run_ctx.deps
    language_name = "German" if chat_ctx.locale == "de" else "English"
    sections: list[str] = [
        _BASE_RULES,
        f"Always reply in {language_name} unless the user explicitly writes in another language.",
    ]

    extra = current_settings(app).system_prompt_extra.strip()
    if extra:
        sections.append(f"## Workspace guidance\n{extra}")

    permitted = [
        provider
        for provider in chat_ctx.providers
        if provider_has_permitted_tools(provider, chat_ctx.ai_context)
    ]

    for provider in permitted:
        try:
            text = await _resolve_provider_instructions(provider, chat_ctx)
        except Exception:
            logger.warning(
                "Chat provider %r instructions failed; skipping provider guidance.",
                provider.id,
                exc_info=True,
            )
            continue
        if text:
            sections.append(f"## {provider.title}\n{text}")

    if chat_ctx.current_path:
        context_parts: list[str] = []
        for provider in permitted:
            if provider.context_resolver is None:
                continue
            try:
                resolved = await provider.context_resolver(chat_ctx, chat_ctx.current_path)
            except Exception:
                logger.warning(
                    "Chat provider %r context_resolver failed for path %r.",
                    provider.id,
                    chat_ctx.current_path,
                    exc_info=True,
                )
                continue
            if resolved and resolved.strip():
                context_parts.append(resolved.strip())
        if context_parts:
            sections.append("## Current page context\n" + "\n\n".join(context_parts))
        else:
            sections.append(f"## Current page\nThe user is viewing {chat_ctx.current_path}.")

    return "\n\n".join(sections)
