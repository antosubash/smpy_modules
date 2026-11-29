"""Report News article references to PageBuilder media assets (#452).

When a host mounts both PageBuilder and News, an article can reference a
PageBuilder media URL (``/media/pagebuilder/...``) in its ``og_image``
(cover/share image) or inside its block JSON (``draft_data`` / ``published_data``).
Registering :class:`NewsMediaUsageChecker` on PageBuilder's media-usage registry
ensures PageBuilder's Media Library sees those references and refuses to delete
in-use assets unless forced.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pagebuilder.contracts import media_usage as pb_media_usage
from simple_module_db import tenant_context
from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from news.core.constants import ARTICLE_EDITOR_URL
from news.models import NOT_TRASHED, ArticleStatus, NewsArticle


def _like_literal(value: str) -> str:
    """Escape LIKE wildcards so asset filenames containing ``_`` match literally."""
    return value.translate(str.maketrans({"%": r"\%", "_": r"\_", "\\": "\\\\"}))


def _matches_url(url: str) -> Any:
    pattern = f"%{_like_literal(url)}%"
    return or_(
        col(NewsArticle.og_image).like(pattern, escape="\\"),
        cast(col(NewsArticle.draft_data), Text).like(pattern, escape="\\"),
        cast(col(NewsArticle.published_data), Text).like(pattern, escape="\\"),
    )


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
    ) -> tuple[list[pb_media_usage.MediaUsageRef], int]:
        clean_urls = [u for u in urls if u]
        if not clean_urls or not tenant_id:
            return [], 0

        with tenant_context(tenant_id):
            base = select(NewsArticle).where(
                NOT_TRASHED,
                col(NewsArticle.tenant_id) == tenant_id,
                or_(*(_matches_url(u) for u in clean_urls)),
            )
            total = int(await db.scalar(select(func.count()).select_from(base.subquery())) or 0)
            if total == 0 or limit <= 0:
                return [], total

            rows = (
                (await db.execute(base.order_by(col(NewsArticle.id).desc()).limit(limit)))
                .scalars()
                .all()
            )

        refs: list[pb_media_usage.MediaUsageRef] = []
        for article in rows:
            article_id = article.id or 0
            is_published = article.status == ArticleStatus.PUBLISHED
            og = article.og_image or ""
            published = str(article.published_data) if article.published_data else ""
            in_live = is_published and any(u in og or u in published for u in clean_urls)
            refs.append(
                pb_media_usage.MediaUsageRef(
                    kind="news_article",
                    id=article_id,
                    title=article.title,
                    url=ARTICLE_EDITOR_URL.format(article_id=article_id),
                    draft_only=not in_live,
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

    checker = NewsMediaUsageChecker()
    registered = pb_media_usage.register_media_usage_checker(app, checker)
    if registered:
        app.state._news_media_usage_registered = checker
    return registered
