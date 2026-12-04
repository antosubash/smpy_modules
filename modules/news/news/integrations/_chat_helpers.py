"""Shared helpers and active-screen context resolver for News chat provider."""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import uuid4

from simple_module_core.access.permissions import (  # pyright: ignore[reportPrivateImportUsage] - public re-export
    grants,
)

from news.content.articles import ArticlesService, empty_article_document
from news.content.translation.extract import extract_article_draft
from news.core import constants
from news.core.errors import ArticleNotFound
from news.core.tenancy import tenant_scope
from news.models import ArticleStatus

if TYPE_CHECKING:
    from sm_chat.contracts import ChatContext

_MAX_BODY_CHARS = 3_000
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_ARTICLE_PATH_RE = re.compile(
    rf"^{re.escape(constants.VIEW_PREFIX)}/articles/(\d+)/(?:edit|body|preview)(?:/|$)"
)


def extract_plain_body(draft_data: dict[str, Any] | None) -> str:
    """Extract bounded plain text from an article's Puck document."""
    extracted = extract_article_draft(title="", meta_description=None, draft_data=draft_data)
    parts: list[str] = []
    for raw in extracted.strings:
        cleaned = _HTML_TAG_RE.sub(" ", raw) if ("<" in raw and ">" in raw) else raw
        cleaned = _WS_RE.sub(" ", html.unescape(cleaned)).strip()
        if cleaned:
            parts.append(cleaned)
    return "\n".join(parts)[:_MAX_BODY_CHARS].strip()


def build_draft_document(title: str, body_text: str) -> dict[str, Any]:
    """Build a minimal Puck document for a new draft article."""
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


async def resolve_article_context(chat_ctx: ChatContext, current_path: str) -> str | None:
    """Resolve active-screen context when viewing or editing a News article."""
    from sm_ai.contracts import ToolPolicy

    match = _ARTICLE_PATH_RE.match(urlsplit(current_path).path)
    if match is None:
        return None
    ai_ctx = chat_ctx.ai_context
    if ai_ctx.session is None or not ToolPolicy(permissions=(constants.PERM_VIEW,)).is_allowed(
        ai_ctx
    ):
        return None
    can_edit = grants(ai_ctx.permissions, constants.PERM_EDIT)
    with tenant_scope(ai_ctx.tenant_id):
        try:
            article = await ArticlesService(ai_ctx.session).get_article(int(match.group(1)))
        except ArticleNotFound:
            return None
    if not can_edit and article.status != ArticleStatus.PUBLISHED:
        return None
    return (
        f"The user is currently viewing News article #{article.id} "
        f"(article_id={article.id}, title={article.title!r}, slug={article.slug!r}, "
        f"status={article.status.value}, locale={article.locale!r}, "
        f"category={article.category!r})."
    )
