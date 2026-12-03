"""Tests for AI-assisted SEO title, meta description, and excerpt suggestions in news (#392)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from news.integrations import ai_seo
from sm_ai.contracts import AiCallError, AiCallResult

from tests.support.app import ROLE_EDITOR, _build_app
from tests.support.stub_auth import stub_user

pytestmark = pytest.mark.asyncio

_SAMPLE_BODY = {
    "content": [
        {
            "type": "Paragraph",
            "props": {
                "id": "Paragraph-12345678-1234-1234-1234-1234567890ab",
                "text": "<p>European researchers published a new solar grid study today.</p>",
                "imageUrl": "https://example.org/solar.jpg",
            },
        }
    ],
    "root": {"props": {}},
}


async def _create_article_with_body(client: AsyncClient, *, locale: str | None = None) -> int:
    payload: dict = {"title": "Solar Grid Study", "slug": f"solar-study-{locale or 'en'}"}
    if locale is not None:
        payload["locale"] = locale
    created = await client.post("/api/news/articles", json=payload)
    assert created.status_code == 201, created.text
    article_id = created.json()["id"]
    body_res = await client.put(
        f"/api/news/articles/{article_id}/body",
        json={"draft_data": _SAMPLE_BODY},
    )
    assert body_res.status_code == 200, body_res.text
    return article_id


async def test_suggest_title_meta_description_and_excerpt_without_mutating_db(
    editor_client, monkeypatch
):
    article_id = await _create_article_with_body(editor_client)
    upd = await editor_client.put(
        f"/api/news/articles/{article_id}",
        json={"meta_description": "Original summary"},
    )
    assert upd.status_code == 200

    mock_call = AsyncMock(
        side_effect=[
            AiCallResult(output=' "Solar Grid Breakthrough"\n', model_name="fast-1"),
            AiCallResult(output="New European solar grid study findings.", model_name="fast-1"),
            AiCallResult(output="Researchers published a solar grid study.", model_name="fast-1"),
        ]
    )
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    for field, expected in [
        ("seo_title", "Solar Grid Breakthrough"),
        ("meta_description", "New European solar grid study findings."),
        ("excerpt", "Researchers published a solar grid study."),
    ]:
        res = await editor_client.post(
            f"/api/news/articles/{article_id}/suggest-seo",
            json={"field": field},
        )
        assert res.status_code == 200, res.text
        assert res.headers["cache-control"] == "private, no-store"
        assert res.json() == {
            "suggestion": expected,
            "field": field,
            "locale": "en",
            "model": "fast-1",
        }

    first = mock_call.await_args_list[0]
    assert first.kwargs["tier"] == "fast"
    assert first.kwargs["source"] == "news:seo_seo_title"
    assert "European researchers published" in first.args[0]
    assert "https://example.org/solar.jpg" not in first.args[0]

    # DB must remain untouched.
    detail = await editor_client.get(f"/api/news/articles/{article_id}/detail")
    assert detail.status_code == 200
    assert detail.json()["title"] == "Solar Grid Study"
    assert detail.json()["meta_description"] == "Original summary"


async def test_suggest_uses_article_locale(bilingual, editor_client, monkeypatch):
    article_id = await _create_article_with_body(editor_client, locale="de")
    mock_call = AsyncMock(return_value=AiCallResult(output="Neue Solarstudie", model_name="fast-1"))
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    res = await editor_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "excerpt"},
    )
    assert res.status_code == 200
    assert res.json()["locale"] == "de"
    assert "'de'" in mock_call.await_args.args[0]


async def test_empty_draft_body_rejected_before_ai_call(editor_client, monkeypatch):
    created = await editor_client.post(
        "/api/news/articles",
        json={"title": "Empty Draft", "slug": "empty-draft"},
    )
    assert created.status_code == 201
    article_id = created.json()["id"]

    mock_call = AsyncMock()
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    res = await editor_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "excerpt"},
    )
    assert res.status_code == 422
    mock_call.assert_not_awaited()


@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        ("ai_not_configured", 503),
        ("quota_exceeded", 402),
        ("invalid_output", 502),
        ("ai_error", 502),
    ],
)
async def test_ai_call_error_mapping(editor_client, monkeypatch, code, expected_status):
    article_id = await _create_article_with_body(editor_client)
    monkeypatch.setattr("sm_ai.contracts.call", AsyncMock(side_effect=AiCallError(code)))

    res = await editor_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "excerpt"},
    )
    assert res.status_code == expected_status
    assert res.json()["detail"] == code


async def test_absent_sm_ai_returns_503_and_dependency_falls_back(editor_client, monkeypatch):
    article_id = await _create_article_with_body(editor_client)
    monkeypatch.setattr(ai_seo, "ai_installed", lambda: False)
    dep = ai_seo.ai_request_dependency()
    assert dep.dependency is ai_seo._no_ai_charge

    res = await editor_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "excerpt"},
    )
    assert res.status_code == 503
    assert res.json()["detail"] == "ai_not_configured"


async def test_permissions(viewer_client, author_client, monkeypatch):
    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Good Excerpt", model_name="fast-1")),
    )
    article_id = await _create_article_with_body(author_client)

    ok = await author_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "excerpt"},
    )
    assert ok.status_code == 200

    denied = await viewer_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "excerpt"},
    )
    assert denied.status_code == 403


async def test_csrf_required(monkeypatch):
    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Suggested", model_name="fast-1")),
    )
    app, state = await _build_app(stub_user((ROLE_EDITOR,)), layout=True)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bare:
            res = await bare.post(
                "/api/news/articles/1/suggest-seo",
                json={"field": "excerpt"},
            )
            assert res.status_code == 403
    finally:
        await state.engine.dispose()


async def test_tenant_isolation(editor_client, monkeypatch):
    from news.models import NewsArticle
    from simple_module_db.scoping.tenancy import tenant_context

    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Secret", model_name="fast-1")),
    )
    async with editor_client.app.state.sm.db.session_factory() as session:
        with tenant_context("tenant-other"):
            other_article = NewsArticle(
                tenant_id="tenant-other",
                title="Other Tenant Story",
                slug="other-tenant-story",
                draft_data=_SAMPLE_BODY,
            )
            session.add(other_article)
            await session.commit()
            await session.refresh(other_article)
            other_id = other_article.id

    # editor_client binds "default" tenant via bind_admin; tenant-other's article must 404.
    res = await editor_client.post(
        f"/api/news/articles/{other_id}/suggest-seo",
        json={"field": "excerpt"},
    )
    assert res.status_code == 404


async def test_layout_only_body_rejected_and_nested_columns_extracted(editor_client, monkeypatch):
    created = await editor_client.post(
        "/api/news/articles",
        json={"title": "Layout Test", "slug": "layout-test"},
    )
    assert created.status_code == 201
    article_id = created.json()["id"]

    mock_call = AsyncMock(return_value=AiCallResult(output="Nested excerpt", model_name="fast-1"))
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    # Layout-only draft with enum props like gap="md" / columns="3" must 422 before AI call.
    layout_only = {
        "content": [{"type": "Grid", "props": {"columns": "3", "gap": "md", "grid": []}}],
        "root": {"props": {}},
    }
    r_empty = await editor_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "meta_description", "draft_data": layout_only},
    )
    assert r_empty.status_code == 422
    mock_call.assert_not_awaited()

    # Nested columns[].content prose is extracted properly.
    nested_columns = {
        "content": [
            {
                "type": "Columns",
                "props": {
                    "gap": "md",
                    "columns": [
                        {"content": [{"type": "Paragraph", "props": {"text": "Nested body text."}}]}
                    ],
                },
            }
        ],
        "root": {"props": {}},
    }
    r_ok = await editor_client.post(
        f"/api/news/articles/{article_id}/suggest-seo",
        json={"field": "meta_description", "draft_data": nested_columns},
    )
    assert r_ok.status_code == 200
    assert "Nested body text." in mock_call.await_args.args[0]
