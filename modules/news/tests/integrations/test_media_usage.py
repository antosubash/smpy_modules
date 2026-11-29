"""News media-usage checker prevents silent deletion of referenced PageBuilder media (#452)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from news.core import locales as news_locales
from news.integrations.media_usage import NewsMediaUsageChecker, register_media_usage_checker
from news.models import ArticleStatus
from news.module import NewsModule
from simple_module_db import tenant_context

from tests.support.bundle_app import PNG_BYTES, article, bundle_host, update

pytestmark = pytest.mark.asyncio

UPLOADS = "/api/pagebuilder/uploads"


async def _upload(client, filename: str = "cover.png", headers: dict | None = None) -> dict:
    resp = await client.post(
        UPLOADS,
        files={"file": (filename, PNG_BYTES, "image/png")},
        headers=headers or {},
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


async def test_on_startup_registers_news_media_usage_checker(tmp_path) -> None:
    async with bundle_host(tmp_path, news=False) as client:
        app = client.app  # type: ignore[attr-defined]
        registry = app.state.pagebuilder.media_usage_checkers
        assert registry.get("news") is None

        module = NewsModule()
        module.register_settings(app)
        try:
            await module.on_startup(app)
            assert isinstance(registry.get("news"), NewsMediaUsageChecker)
            # Calling again is idempotent (e.g. double lifespan startup).
            assert register_media_usage_checker(app) is True
            assert len(registry) == 1
        finally:
            await module.on_shutdown(app)
            news_locales.reset()


async def test_cover_image_refuses_checked_delete_and_force_deletes(tmp_path) -> None:
    async with bundle_host(tmp_path, news=True) as client:
        assert register_media_usage_checker(client.app) is True  # type: ignore[attr-defined]
        asset = await _upload(client, "hero.png")
        row = await article(
            client,
            "spring-release",
            title="Spring release",
            og_image=asset["url"],
            status=ArticleStatus.PUBLISHED,
            published_data={"content": []},
        )

        detail = await client.get(f"{UPLOADS}/{asset['id']}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["external_usages_total"] == 1
        assert body["external_usages"] == [
            {
                "kind": "news_article",
                "id": row.id,
                "title": "Spring release",
                "url": f"/admin/news/articles/{row.id}/edit",
                "draft_only": False,
            }
        ]

        refused = await client.delete(f"{UPLOADS}/{asset['id']}/checked")
        assert refused.status_code == 409
        conflict = refused.json()
        assert conflict["code"] == "media_in_use"
        assert "Spring release" in conflict["detail"]
        assert conflict["external_references_total"] == 1
        assert conflict["external_references"][0]["id"] == row.id

        forced = await client.delete(f"{UPLOADS}/{asset['id']}/checked", params={"force": "true"})
        assert forced.status_code == 204
        assert (await client.get(f"{UPLOADS}/{asset['id']}")).status_code == 404


async def test_body_image_block_refuses_delete_and_trashed_article_does_not(tmp_path) -> None:
    async with bundle_host(tmp_path, news=True) as client:
        assert register_media_usage_checker(client.app) is True  # type: ignore[attr-defined]
        asset = await _upload(client, "inline.png")
        row = await article(
            client,
            "field-report",
            title="Field report",
            status=ArticleStatus.DRAFT,
            draft_data={"content": [{"type": "Image", "props": {"src": asset["url"]}}]},
        )

        refused = await client.delete(f"{UPLOADS}/{asset['id']}/checked")
        assert refused.status_code == 409
        ref = refused.json()["external_references"][0]
        assert ref["title"] == "Field report"
        assert ref["draft_only"] is True

        # Moving the article to trash releases the asset.
        from news.models import NewsArticle

        await update(client, NewsArticle, row.id or 0, deleted_at=datetime.now(UTC))
        deleted = await client.delete(f"{UPLOADS}/{asset['id']}/checked")
        assert deleted.status_code == 204


async def test_other_tenant_article_does_not_block_delete(tmp_path) -> None:
    async with bundle_host(tmp_path, news=True, multi=True) as client:
        assert register_media_usage_checker(client.app) is True  # type: ignore[attr-defined]
        tenant_a = {"x-tenant": "tenant-a"}
        asset = await _upload(client, "scoped.png", headers=tenant_a)

        # Tenant B creates an article pointing at Tenant A's media URL.
        with tenant_context("tenant-b"):
            await article(
                client,
                "cross-tenant",
                title="Tenant B article",
                tenant_id="tenant-b",
                og_image=asset["url"],
                status=ArticleStatus.PUBLISHED,
                published_data={"content": []},
            )

        detail = await client.get(f"{UPLOADS}/{asset['id']}", headers=tenant_a)
        assert detail.status_code == 200
        assert detail.json()["external_usages"] == []
        assert detail.json()["external_usages_total"] == 0

        deleted = await client.delete(f"{UPLOADS}/{asset['id']}/checked", headers=tenant_a)
        assert deleted.status_code == 204
