"""Report News article references to PageBuilder media assets (#452).

When a host mounts both PageBuilder and News, an article can reference a
PageBuilder media URL (``/media/pagebuilder/...``) in its ``og_image``
(cover/share image) or inside its block JSON (``draft_data`` / ``published_data``).
Registering :class:`NewsMediaUsageChecker` on PageBuilder's media-usage registry
ensures PageBuilder's Media Library sees those references and refuses to delete
in-use assets unless forced.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from simple_module_core.access.permissions import grants  # pyright: ignore[reportPrivateImportUsage]
from simple_module_db import tenant_context
from sqlalchemy import Text, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from news.core.constants import ARTICLE_EDITOR_URL, PERM_EDIT, PERM_VIEW
from news.models import NOT_TRASHED, ArticleStatus, NewsArticle

if TYPE_CHECKING:
    from pagebuilder.contracts import media_usage as pb_media_usage


def _like_literal(value: str) -> str:
    """Escape LIKE wildcards so asset filenames containing ``_`` match literally."""
    return value.translate(str.maketrans({"%": r"\%", "_": r"\_", "\\": "\\\\"}))


def _matches_url_coarse(url: str) -> Any:
    """Coarse SQL LIKE prefilter; exact URL boundaries are verified in Python."""
    pattern = f"%{_like_literal(url)}%"
    return or_(
        col(NewsArticle.og_image).like(pattern, escape="\\"),
        cast(col(NewsArticle.draft_data), Text).like(pattern, escape="\\"),
        cast(col(NewsArticle.published_data), Text).like(pattern, escape="\\"),
    )


def _compile_url_pattern(urls: Sequence[str]) -> re.Pattern[str]:
    escaped = "|".join(re.escape(u) for u in urls)
    # Match an exact path boundary: preceded by start, delimiter, or an origin,
    # and followed by end-of-string or a non-path terminator (not another
    # filename char like `foo.png2` or `foo.png.bak`).
    return re.compile(
        rf"(?:^|[\s\"'(\[<,=:()]|https?://[^/\s\"'()<>]+)(?:{escaped})(?=$|[\s\"')>\]?,#])"
    )


def _string_references_url(
    value: str | None, url_set: frozenset[str], pattern: re.Pattern[str]
) -> bool:
    if not value:
        return False
    stripped = value.strip()
    if stripped:
        try:
            if urlsplit(stripped).path in url_set:
                return True
        except ValueError:
            pass
    return pattern.search(value) is not None


def _json_references_url(
    node: Any, url_set: frozenset[str], pattern: re.Pattern[str]
) -> bool:
    if isinstance(node, str):
        return _string_references_url(node, url_set, pattern)
    if isinstance(node, dict):
        return any(_json_references_url(v, url_set, pattern) for v in node.values())
    if isinstance(node, list | tuple):
        return any(_json_references_url(item, url_set, pattern) for item in node)
    return False


class NewsMediaUsageChecker:
    """Finds non-trashed News articles in one tenant referencing a PageBuilder asset."""

    name: str = "news"

    async def find_usages(
        self,
        db: AsyncSession,
        urls: Sequence[str],
        *,
        tenant_id: str,
        limit: int = 20,
        permissions: frozenset[str] | None = None,
    ) -> tuple[list[pb_media_usage.MediaUsageRef], int]:
        clean_urls = [u for u in urls if u]
        if not clean_urls or not tenant_id:
            return [], 0

        url_set = frozenset(clean_urls)
        pattern = _compile_url_pattern(clean_urls)

        with tenant_context(tenant_id):
            stmt = (
                select(NewsArticle)
                .where(
                    NOT_TRASHED,
                    col(NewsArticle.tenant_id) == tenant_id,
                    or_(*(_matches_url_coarse(u) for u in clean_urls)),
                )
                .order_by(col(NewsArticle.id).desc())
            )
            candidates = (await db.execute(stmt)).scalars().all()

        can_see_drafts = permissions is None or grants(permissions, PERM_EDIT)
        can_read_news = (
            permissions is None
            or grants(permissions, PERM_VIEW)
            or grants(permissions, PERM_EDIT)
        )

        refs: list[pb_media_usage.MediaUsageRef] = []
        total = 0
        for article in candidates:
            in_og = _string_references_url(article.og_image, url_set, pattern)
            in_published = _json_references_url(article.published_data, url_set, pattern)
            in_draft = _json_references_url(article.draft_data, url_set, pattern)
            if not (in_og or in_published or in_draft):
                continue

            total += 1
            is_published = article.status == ArticleStatus.PUBLISHED
            in_live = is_published and (in_og or in_published)
            draft_only = not in_live

            visible = can_see_drafts if (not is_published or draft_only) else can_read_news
            if not visible or len(refs) >= limit:
                continue

            article_id = article.id or 0
            from pagebuilder.contracts import media_usage as pb_media_usage

            refs.append(
                pb_media_usage.MediaUsageRef(
                    kind="news_article",
                    id=article_id,
                    title=article.title,
                    url=ARTICLE_EDITOR_URL.format(article_id=article_id),
                    draft_only=draft_only,
                )
            )
        return refs, total


def register_media_usage_checker(app: Any) -> bool:
    """Register :class:`NewsMediaUsageChecker` on *app* when PageBuilder is mounted."""
    services = getattr(app.state, "pagebuilder", None)
    registry = getattr(services, "media_usage_checkers", None)
    previous = getattr(app.state, "_news_media_usage_registered", None)
    if previous is not None and registry is not None and registry.get(previous.name) is previous:
        return True

    from pagebuilder.contracts import media_usage as pb_media_usage

    checker = NewsMediaUsageChecker()
    registered = pb_media_usage.register_media_usage_checker(app, checker)
    if registered:
        app.state._news_media_usage_registered = checker
    return registered
