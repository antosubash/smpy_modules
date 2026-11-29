"""News media-usage checker prevents silent deletion of referenced PageBuilder media (#452)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from news.core import locales as news_locales
from news.integrations.media_usage import NewsMediaUsageChecker, register_media_usage_checker
from news.models import ArticleStatus
from news.module import NewsModule
from simple_module_db import tenant_context

from tests.support.bundle_app import PNG_BYTES, article, as_role, bundle_host, update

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


async def test_pagebuilder_only_user_is_blocked_without_leaking_news_draft_details(
    tmp_path,
) -> None:
    async with bundle_host(tmp_path, news=True) as client:
        assert register_media_usage_checker(client.app) is True  # type: ignore[attr-defined]
        asset = await _upload(client, "embargoed.png")
        secret_title = "Confidential Merger Draft"
        row = await article(
            client,
            "confidential-merger",
            title=secret_title,
            status=ArticleStatus.DRAFT,
            og_image=asset["url"],
        )

        pb_only = as_role("pb")
        detail = await client.get(f"{UPLOADS}/{asset['id']}", headers=pb_only)
        assert detail.status_code == 200
        assert detail.json()["external_usages"] == []
        assert detail.json()["external_usages_total"] == 1
        assert secret_title not in detail.text
        assert "confidential-merger" not in detail.text
        assert f"/admin/news/articles/{row.id}/edit" not in detail.text

        refused = await client.delete(f"{UPLOADS}/{asset['id']}/checked", headers=pb_only)
        assert refused.status_code == 409
        conflict = refused.json()
        assert conflict["code"] == "media_in_use"
        assert conflict["external_references"] == []
        assert conflict["external_references_total"] == 1
        assert secret_title not in refused.text
        assert "confidential-merger" not in refused.text
        assert f"/admin/news/articles/{row.id}/edit" not in refused.text


async def test_url_prefix_collision_does_not_false_match_or_misclassify_draft_only(
    tmp_path,
) -> None:
    async with bundle_host(tmp_path, news=True) as client:
        assert register_media_usage_checker(client.app) is True  # type: ignore[attr-defined]
        asset = await _upload(client, "photo.png")
        near_miss = f"{asset['url']}2"

        # Near-miss suffix in both og_image and body Image block must NOT match.
        await article(
            client,
            "suffix-collision",
            title="Suffix collision",
            status=ArticleStatus.PUBLISHED,
            og_image=near_miss,
            draft_data={"content": [{"type": "Image", "props": {"src": near_miss}}]},
            published_data={"content": [{"type": "Image", "props": {"src": near_miss}}]},
        )

        detail = await client.get(f"{UPLOADS}/{asset['id']}")
        assert detail.status_code == 200
        assert detail.json()["external_usages"] == []
        assert detail.json()["external_usages_total"] == 0

        # Exact URL only in draft_data while published_data holds near_miss -> draft_only=True.
        await article(
            client,
            "draft-exact-published-suffix",
            title="Draft exact only",
            status=ArticleStatus.PUBLISHED,
            og_image=near_miss,
            draft_data={"content": [{"type": "Image", "props": {"src": asset["url"]}}]},
            published_data={"content": [{"type": "Image", "props": {"src": near_miss}}]},
        )

        detail2 = await client.get(f"{UPLOADS}/{asset['id']}")
        assert detail2.status_code == 200
        body = detail2.json()
        assert body["external_usages_total"] == 1
        assert body["external_usages"][0]["title"] == "Draft exact only"
        assert body["external_usages"][0]["draft_only"] is True

        # Asset with only suffix-collision articles (no exact match) can be deleted.
        asset2 = await _upload(client, "standalone.png")
        await article(
            client,
            "suffix-only-deletable",
            title="Suffix only",
            og_image=f"{asset2['url']}2",
            draft_data={"content": [{"type": "Image", "props": {"src": f"{asset2['url']}2"}}]},
        )
        deleted = await client.delete(f"{UPLOADS}/{asset2['id']}/checked")
        assert deleted.status_code == 204


async def test_malformed_url_text_in_article_body_does_not_crash_usage_check(tmp_path) -> None:
    """Paragraph text like ``http://[`` must not raise ValueError from urlsplit (#452)."""
    async with bundle_host(tmp_path, news=True) as client:
        assert register_media_usage_checker(client.app) is True  # type: ignore[attr-defined]
        asset = await _upload(client, "malformed-text.png")
        await article(
            client,
            "malformed-text-article",
            title="Malformed text",
            draft_data={
                "content": [
                    {"type": "Paragraph", "props": {"text": "http://["}},
                    {"type": "Image", "props": {"src": asset["url"]}},
                ]
            },
        )
        detail = await client.get(f"{UPLOADS}/{asset['id']}")
        assert detail.status_code == 200
        assert detail.json()["external_usages_total"] == 1
        refused = await client.delete(f"{UPLOADS}/{asset['id']}/checked")
        assert refused.status_code == 409
