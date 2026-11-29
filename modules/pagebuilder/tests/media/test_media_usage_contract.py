"""Cross-module media-usage contract: registration, 409 refusal, force-delete, tenancy (#452)."""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from pagebuilder.contracts import media_usage as pb_contract
from pagebuilder.contracts.media_usage import (
    MediaUsageChecker,
    MediaUsageRef,
    register_media_usage_checker,
)
from pagebuilder.media.usage_registry import MediaUsageRegistry
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support.app import PNG_BYTES

API = "/api/pagebuilder"


class _StubChecker:
    def __init__(
        self,
        name: str = "stub",
        refs_by_tenant: dict[str, list[MediaUsageRef]] | None = None,
    ) -> None:
        self.name = name
        self.refs_by_tenant = refs_by_tenant or {}
        self.calls: list[tuple[list[str], str, int]] = []

    async def find_usages(
        self,
        db: AsyncSession,
        urls: Sequence[str],
        *,
        tenant_id: str,
        limit: int = 20,
        permissions: frozenset[str] | None = None,
    ) -> tuple[list[MediaUsageRef], int]:
        self.calls.append((list(urls), tenant_id, limit))
        matches = list(self.refs_by_tenant.get(tenant_id, []))
        return matches[:limit], len(matches)


def test_registration_returns_false_when_pagebuilder_is_not_mounted() -> None:
    app = SimpleNamespace(state=SimpleNamespace())
    assert register_media_usage_checker(app, _StubChecker()) is False


def test_registration_validates_name_and_rejects_duplicates() -> None:
    registry = MediaUsageRegistry()
    app = SimpleNamespace(
        state=SimpleNamespace(pagebuilder=SimpleNamespace(media_usage_checkers=registry))
    )
    checker = _StubChecker("news")
    assert isinstance(checker, MediaUsageChecker)
    assert register_media_usage_checker(app, checker) is True
    assert registry.get("news") is checker

    with pytest.raises(ValueError, match="already registered"):
        register_media_usage_checker(app, _StubChecker("news"))

    with pytest.raises(ValueError, match="must match"):
        register_media_usage_checker(app, _StubChecker("Bad-Name"))


@pytest.mark.asyncio
async def test_checked_delete_refuses_sibling_usage_and_force_overrides(
    authed_client: AsyncClient,
) -> None:
    app = authed_client._transport.app  # type: ignore[union-attr]
    created = await authed_client.post(
        f"{API}/uploads",
        files={"file": ("shared.png", PNG_BYTES, "image/png")},
    )
    assert created.status_code in (200, 201), created.text
    asset = created.json()

    await authed_client.post(
        f"{API}/pages",
        json={
            "title": "Landing page",
            "slug": "landing-page",
            "draft_data": {"content": [{"type": "Image", "props": {"src": asset["url"]}}]},
        },
    )

    ref = MediaUsageRef(
        kind="news_article",
        id=42,
        title="Launch announcement",
        url="/admin/news/articles/42/edit",
        draft_only=False,
    )
    checker = _StubChecker("news", refs_by_tenant={"default": [ref], "other": []})
    assert pb_contract.register_media_usage_checker(app, checker) is True

    detail = await authed_client.get(f"{API}/uploads/{asset['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["used_in_total"] == 1
    assert body["external_usages_total"] == 1
    assert body["external_usages"] == [
        {
            "kind": "news_article",
            "id": 42,
            "title": "Launch announcement",
            "url": "/admin/news/articles/42/edit",
            "draft_only": False,
        }
    ]

    refused = await authed_client.delete(f"{API}/uploads/{asset['id']}/checked")
    assert refused.status_code == 409
    conflict = refused.json()
    assert conflict["code"] == "media_in_use"
    assert "Landing page" in conflict["detail"]
    assert "Launch announcement" in conflict["detail"]
    assert conflict["pages_total"] == 1
    assert [p["title"] for p in conflict["pages"]] == ["Landing page"]
    assert conflict["external_references_total"] == 1
    assert conflict["external_references"][0]["title"] == "Launch announcement"
    assert conflict["external_references"][0]["url"] == "/admin/news/articles/42/edit"

    forced = await authed_client.delete(
        f"{API}/uploads/{asset['id']}/checked", params={"force": "true"}
    )
    assert forced.status_code == 204
    assert (await authed_client.get(f"{API}/uploads/{asset['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_sibling_checker_only_blocks_matching_tenant(
    authed_client: AsyncClient,
) -> None:
    app = authed_client._transport.app  # type: ignore[union-attr]
    created = await authed_client.post(
        f"{API}/uploads",
        files={"file": ("tenant-scoped.png", PNG_BYTES, "image/png")},
    )
    asset = created.json()

    # Only tenant "other" holds a reference; the active request runs in "default".
    checker = _StubChecker(
        "news_other",
        refs_by_tenant={
            "other": [
                MediaUsageRef(
                    kind="news_article",
                    id=7,
                    title="Other tenant article",
                    url="/admin/news/articles/7/edit",
                )
            ]
        },
    )
    assert register_media_usage_checker(app, checker) is True

    detail = await authed_client.get(f"{API}/uploads/{asset['id']}")
    assert detail.status_code == 200
    assert detail.json()["external_usages"] == []
    assert detail.json()["external_usages_total"] == 0
    assert checker.calls[-1][1] == "default"

    deleted = await authed_client.delete(f"{API}/uploads/{asset['id']}/checked")
    assert deleted.status_code == 204
