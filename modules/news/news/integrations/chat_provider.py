"""Optional ``simple_module_chat`` provider for News.

Registers read tools (gated by ``news.view``) and a HITL-gated draft-article
creation tool (gated by ``news.edit``) when ``simple_module_chat`` and
``simple_module_ai`` are installed. Never publishes or deletes articles.
"""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import FastAPI
from simple_module_core.access.permissions import grants  # pyright: ignore[reportPrivateImportUsage] - public re-export
from sqlalchemy.ext.asyncio import AsyncSession

from news.content import service as news_service
from news.content.articles import ArticlesService, empty_article_document
from news.content.taxonomy import category_service
from news.content.translation.extract import extract_article_draft
from news.core import constants
from news.core.errors import ArticleNotFound
from news.core.tenancy import tenant_scope
from news.models import ArticleStatus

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

PROVIDER_ID = "news"
PROVIDER_TITLE = "News"
_MAX_BODY_CHARS = 3_000
_MAX_LIMIT = 50
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_INSTRUCTIONS = (
    "You can inspect News articles and categories, and propose new draft articles. "
    "You can never publish, delete, or edit published articles. "
    "Always include the clickable admin_url when referring to a specific article."
)


def _require_session(ctx: RunContext[ChatContext]) -> AsyncSession:
    session = ctx.deps.ai_context.session
    if session is None:
        raise RuntimeError("News chat tools require an active database session.")
    return session


def _clamp_limit(limit: int, default: int) -> int:
    if limit <= 0:
        return default
    return min(limit, _MAX_LIMIT)


def _article_admin_url(article_id: int | None) -> str:
    return constants.ARTICLE_EDITOR_URL.format(article_id=article_id)


def _extract_plain_body(draft_data: dict[str, Any] | None) -> str:
    extracted = extract_article_draft(title="", meta_description=None, draft_data=draft_data)
    parts: list[str] = []
    for raw in extracted.strings:
        cleaned = _HTML_TAG_RE.sub(" ", raw) if ("<" in raw and ">" in raw) else raw
        cleaned = _WS_RE.sub(" ", html.unescape(cleaned)).strip()
        if cleaned:
            parts.append(cleaned)
    return "\n".join(parts)[:_MAX_BODY_CHARS].strip()


def _build_draft_document(title: str, body_text: str) -> dict[str, Any]:
    doc = empty_article_document(title)
    cleaned_body = body_text.strip()
    if cleaned_body:
        doc["content"] = [
            {
                "type": "Text",
                "props": {"id": f"Text-{uuid4()}", "text": cleaned_body},
            }
        ]
    return doc


def build_chat_provider() -> ChatProvider:
    """Build the News ``ChatProvider`` descriptor."""
    from pydantic_ai.toolsets import FunctionToolset
    from sm_ai.contracts import ToolPolicy
    from sm_chat.contracts import ChatSuggestedPrompt

    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def list_articles(
        ctx: RunContext[ChatContext],
        status: str | None = None,
        locale: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List News articles filtered by optional status and locale."""
        db = _require_session(ctx)
        clamped = _clamp_limit(limit, 20)
        can_edit = grants(ctx.deps.ai_context.permissions, constants.PERM_EDIT)
        clean_status = status.strip().lower() if status and status.strip() else None
        if not can_edit and clean_status and clean_status != ArticleStatus.PUBLISHED.value:
            return []
        clean_locale = locale.strip() if locale and locale.strip() else None
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            items, _ = await news_service.list_articles(
                db,
                status=clean_status if can_edit else ArticleStatus.PUBLISHED.value,
                locale=clean_locale,
                limit=clamped,
                include_drafts=can_edit,
                with_total=False,
            )
        return [
            {
                "id": str(item.id),
                "title": item.title,
                "slug": item.slug,
                "locale": item.locale,
                "status": (
                    item.status.value
                    if isinstance(item.status, ArticleStatus)
                    else str(item.status)
                ),
                "excerpt": item.excerpt or "",
                "published_at": item.published_at.isoformat() if item.published_at else None,
                "admin_url": _article_admin_url(item.id),
            }
            for item in items
        ]

    @toolset.tool
    async def get_article(
        ctx: RunContext[ChatContext],
        article_id: str,
    ) -> dict[str, Any]:
        """Return metadata, SEO fields, excerpt, category, and plain-text body summary."""
        db = _require_session(ctx)
        try:
            aid = int(article_id)
        except ValueError:
            return {"error": f"Invalid article_id: {article_id!r}"}
        can_edit = grants(ctx.deps.ai_context.permissions, constants.PERM_EDIT)
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            try:
                article = await ArticlesService(db).get_article(aid)
            except ArticleNotFound:
                return {"error": "Article not found"}
        if not can_edit and article.status != ArticleStatus.PUBLISHED:
            return {"error": "Article not found"}
        body_source = article.draft_data if can_edit else article.published_data
        return {
            "id": str(article.id),
            "title": article.title,
            "slug": article.slug,
            "locale": article.locale,
            "status": article.status.value,
            "excerpt": article.meta_description or "",
            "meta_description": article.meta_description,
            "canonical_url": article.canonical_url,
            "index_in_search": article.index_in_search,
            "category": article.category,
            "published_at": article.published_at.isoformat() if article.published_at else None,
            "body_summary": _extract_plain_body(body_source),
            "admin_url": _article_admin_url(article.id),
        }

    @toolset.tool
    async def list_categories(ctx: RunContext[ChatContext]) -> list[dict[str, Any]]:
        """List News categories with their id, name, and slug."""
        db = _require_session(ctx)
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            rows = await category_service.list_categories(db)
        return [
            {"id": str(cat.id), "name": cat.name, "slug": cat.slug}
            for cat in rows
            if not cat.is_system
        ]

    @toolset.tool
    async def create_draft_article(
        ctx: RunContext[ChatContext],
        title: str,
        excerpt: str = "",
        body_text: str = "",
        locale: str = "en",
        category_slug: str | None = None,
    ) -> dict[str, Any]:
        """Create a new DRAFT News article (never published)."""
        db = _require_session(ctx)
        clean_title = title.strip()
        clean_locale = locale.strip() if locale and locale.strip() else None
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            category_name = ""
            if category_slug and category_slug.strip():
                raw_cat = category_slug.strip()
                category_name = await news_service.resolve_category_slug(db, raw_cat) or raw_cat
            article = await ArticlesService(db).create(
                title=clean_title,
                locale=clean_locale,
                category=category_name,
                draft_data=_build_draft_document(clean_title, body_text),
            )
            if excerpt.strip():
                article.meta_description = excerpt.strip()
                db.add(article)
                await db.flush()
                await db.refresh(article)
        return {
            "id": str(article.id),
            "title": article.title,
            "slug": article.slug,
            "locale": article.locale,
            "status": ArticleStatus.DRAFT.value,
            "admin_url": _article_admin_url(article.id),
        }

    read_policy = ToolPolicy(permissions=(constants.PERM_VIEW,))
    draft_policy = ToolPolicy(
        permissions=(constants.PERM_EDIT,),
        requires_approval=True,
        approval_metadata={"module": PROVIDER_ID, "action": "create_draft_article"},
    )
    return ChatProvider(
        id=PROVIDER_ID,
        title=PROVIDER_TITLE,
        instructions=_INSTRUCTIONS,
        toolset=toolset,
        policies={
            "list_articles": read_policy,
            "get_article": read_policy,
            "list_categories": read_policy,
            "create_draft_article": draft_policy,
        },
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="news.summarize_latest",
                label="Summarize our latest news articles",
                prompt="Summarize our latest news articles and their publication status.",
                required_permissions=(constants.PERM_VIEW,),
            ),
            ChatSuggestedPrompt(
                id="news.draft_outline",
                label="Draft a news article outline",
                prompt="Help me draft a news article outline based on our recent categories.",
                required_permissions=(constants.PERM_VIEW,),
            ),
        ),
    )


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the News chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(), replace=True)
