"""Optional read-only ``simple_module_chat`` provider for unified workspace search."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from sm_search.contracts.registry import list_search_sources
from sm_search.core import constants
from sm_search.core.settings import current_settings
from sm_search.query.engine import search_admin

if TYPE_CHECKING:
    from pydantic_ai import RunContext
    from sm_chat.contracts import ChatContext, ChatProvider
else:
    try:
        from pydantic_ai import RunContext
        from sm_chat.contracts import ChatContext, ChatProvider
    except ImportError:  # pragma: no cover - optional [chat] extra absent
        RunContext = Any
        ChatContext = Any
        ChatProvider = Any

PROVIDER_ID = "search"
PROVIDER_TITLE = "Search"
_MAX_LIMIT = 20

_INSTRUCTIONS = (
    "You can search indexed workspace content (pages, articles, images, events, records) "
    "in a single read-only query using search__search_workspace. "
    "Results automatically respect the user's permissions and tenant scope. "
    "Always include the admin_url or url when citing a result."
)


@dataclass(frozen=True, slots=True)
class _ChatPrincipal:
    """Lightweight principal built from ``AiRequestContext`` for SQL visibility filters."""

    id: str
    user_id: str
    roles: frozenset[str]
    permissions: frozenset[str]


def _require_session(ctx: RunContext[ChatContext]) -> AsyncSession:
    session = ctx.deps.ai_context.session
    if session is None:
        raise RuntimeError("Search chat tools require an active database session.")
    return session


def build_chat_provider(app: FastAPI) -> ChatProvider:
    """Build the read-only Search ``ChatProvider`` descriptor."""
    from pydantic_ai.toolsets import FunctionToolset
    from sm_ai.contracts import ToolPolicy
    from sm_chat.contracts import ChatSuggestedPrompt

    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def search_workspace(
        ctx: RunContext[ChatContext],
        query: str,
        source: str | None = None,
        locale: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Search indexed workspace content respecting the caller's permissions."""
        db = _require_session(ctx)
        clamped = max(1, min(limit, _MAX_LIMIT))
        ai_ctx = ctx.deps.ai_context
        source_ids = [source.strip()] if source and source.strip() else None
        clean_locale = locale.strip() if locale and locale.strip() else None
        principal = _ChatPrincipal(
            id=ai_ctx.user_id,
            user_id=ai_ctx.user_id,
            roles=frozenset(ai_ctx.roles),
            permissions=frozenset(ai_ctx.permissions),
        )
        result = await search_admin(
            db,
            ai_ctx.tenant_id,
            query,
            list_search_sources(app),
            ai_ctx.permissions,
            principal,
            locale=clean_locale,
            source_ids=source_ids,
            limit=clamped,
            settings=current_settings(app),
        )
        return {
            "query": result.query,
            "total": result.total,
            "mode": result.mode,
            "hits": [
                {
                    "source_id": h.source_id,
                    "doc_id": h.doc_id,
                    "title": h.title,
                    "snippet": h.snippet,
                    "url": h.url,
                    "admin_url": h.admin_url,
                    "locale": h.locale,
                    "is_published": h.is_published,
                }
                for h in result.hits
            ],
        }

    read_policy = ToolPolicy(permissions=(constants.PERM_VIEW,))
    return ChatProvider(
        id=PROVIDER_ID,
        title=PROVIDER_TITLE,
        instructions=_INSTRUCTIONS,
        toolset=toolset,
        policies={"search_workspace": read_policy},
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="search.find_content",
                label="Search across workspace content",
                prompt="Search our workspace for recent published content.",
                required_permissions=(constants.PERM_VIEW,),
            ),
        ),
    )


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the Search chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(app), replace=True)
