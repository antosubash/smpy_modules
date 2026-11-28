"""Public GET /api/news/categories returns stored slugs (null for unmanaged) (#486)."""

from __future__ import annotations

import pytest
from news.content import service
from news.content.taxonomy import category_service
from news.core.constants import ROUTE_PREFIX_API
from news.models import ArticleStatus

from tests.support.factories import make_article

pytestmark = pytest.mark.asyncio

ARTICLES = f"{ROUTE_PREFIX_API}/articles"
CATEGORIES = f"{ROUTE_PREFIX_API}/categories"


async def _seed_categories(client) -> None:
    async with client.db_state.session_factory() as db:
        await category_service.create(db, name="Wildbienen", slug="bienen")
        await category_service.create(db, name="Internal Drafts", slug="internal-drafts")
        await make_article(db, slug="pub-1", title="Pub", category="Wildbienen")
        await make_article(
            db,
            slug="draft-1",
            title="Draft",
            category="Internal Drafts",
            status=ArticleStatus.DRAFT,
        )
        await db.commit()


class TestPublicCategorySlugs:
    async def test_returns_stored_slugs_and_null_for_unmanaged_free_text(self, db) -> None:
        await category_service.create(db, name="Field Notes")
        await category_service.create(db, name="Wildbienen", slug="bienen")
        # Another managed category owns the slug that slugify("Ad Hoc Notes") would produce.
        await category_service.create(db, name="Other Category", slug="ad-hoc-notes")
        await make_article(db, slug="a1", title="One", category="Field Notes")
        await make_article(db, slug="a2", title="Two", category="Wildbienen")
        await make_article(db, slug="a3", title="Three", category="Wildbienen")
        await make_article(db, slug="a4", title="Four", category="Other Category")
        await make_article(db, slug="a5", title="Five", category="Ad Hoc Notes")
        await db.commit()

        listed = await service.list_categories(db)
        by_name = {item.category: item for item in listed}

        assert by_name["Field Notes"].slug == "field-notes"
        assert by_name["Field Notes"].count == 1
        assert by_name["Wildbienen"].slug == "bienen"
        assert by_name["Wildbienen"].count == 2
        assert by_name["Other Category"].slug == "ad-hoc-notes"
        assert by_name["Ad Hoc Notes"].slug is None
        assert by_name["Ad Hoc Notes"].count == 1

        # Every returned slug (or category name when slug is None) resolves back to its articles.
        for item in listed:
            query_value = item.slug or item.category
            articles, total = await service.list_articles(db, category=query_value)
            assert total == item.count
            assert {a.category for a in articles} == {item.category}

    async def test_anon_http_endpoint_returns_resolvable_slug_and_omits_drafts(
        self, anon_client
    ) -> None:
        await _seed_categories(anon_client)

        body = (await anon_client.get(CATEGORIES)).json()
        assert body == {
            "items": [{"category": "Wildbienen", "slug": "bienen", "count": 1}]
        }

        slug = body["items"][0]["slug"]
        filtered = (await anon_client.get(ARTICLES, params={"category": slug})).json()
        assert filtered["total"] == 1
        assert filtered["items"][0]["category"] == "Wildbienen"

    async def test_editor_http_endpoint_includes_draft_categories_with_slug(
        self, editor_client
    ) -> None:
        await _seed_categories(editor_client)

        body = (await editor_client.get(CATEGORIES)).json()
        assert body == {
            "items": [
                {"category": "Wildbienen", "slug": "bienen", "count": 1},
                {"category": "Internal Drafts", "slug": "internal-drafts", "count": 1},
            ]
        }
