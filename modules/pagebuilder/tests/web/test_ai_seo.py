"""Tests for AI-assisted SEO title and meta description suggestions in pagebuilder (#392)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from pagebuilder.content import ai_seo
from sm_ai.contracts import AiCallError, AiCallResult

from tests.support.app import _client_fixture

_SAMPLE_DRAFT = {
    "content": [
        {
            "type": "Hero",
            "props": {
                "id": "Hero-12345678-1234-1234-1234-1234567890ab",
                "title": "Climate Research Highlights",
                "subtitle": "<p>New findings on alpine glaciers &amp; water reserves.</p>",
                "imageUrl": "https://example.org/glacier.jpg",
                "bgColor": "#112233",
            },
        }
    ],
    "root": {"props": {}},
}


@pytest.mark.asyncio
async def test_suggest_meta_title_and_description_without_mutating_db(authed_client, monkeypatch):
    created = await authed_client.post(
        "/api/pagebuilder/pages",
        json={
            "title": "Climate Report",
            "slug": "climate-report",
            "meta_title": "Original SEO Title",
            "meta_description": "Original SEO Description",
            "draft_data": _SAMPLE_DRAFT,
        },
    )
    assert created.status_code == 201
    page_id = created.json()["id"]

    mock_call = AsyncMock(
        side_effect=[
            AiCallResult(output='  "Alpine Glaciers\n& Water Reserves"\r\n', model_name="fast-1"),
            AiCallResult(output="Explore new findings on alpine glaciers.", model_name="fast-1"),
        ]
    )
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    res_title = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "page_id": page_id},
    )
    assert res_title.status_code == 200
    assert res_title.headers["cache-control"] == "private, no-store"
    assert res_title.json() == {
        "suggestion": "Alpine Glaciers & Water Reserves",
        "field": "meta_title",
        "locale": "en",
        "model": "fast-1",
    }

    res_desc = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_description", "page_id": page_id},
    )
    assert res_desc.status_code == 200
    assert res_desc.json()["suggestion"] == "Explore new findings on alpine glaciers."

    # Verify tier="fast", source, and sanitized prompt content (no raw URLs or hex colors).
    first_call = mock_call.await_args_list[0]
    assert first_call.kwargs["tier"] == "fast"
    assert first_call.kwargs["source"] == "pagebuilder:seo_meta_title"
    prompt = first_call.args[0]
    assert "Climate Research Highlights" in prompt
    assert "alpine glaciers & water reserves" in prompt
    assert "https://example.org/glacier.jpg" not in prompt
    assert "#112233" not in prompt

    # DB must remain completely untouched.
    fetched = await authed_client.get(f"/api/pagebuilder/pages/{page_id}")
    assert fetched.status_code == 200
    assert fetched.json()["meta_title"] == "Original SEO Title"
    assert fetched.json()["meta_description"] == "Original SEO Description"


@pytest.mark.asyncio
async def test_suggest_uses_content_locale_and_rejects_unknown_locale(
    bilingual_client, monkeypatch
):
    mock_call = AsyncMock(
        return_value=AiCallResult(output="Alpengletscher Bericht", model_name="m")
    )
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    res = await bilingual_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={
            "field": "meta_title",
            "locale": "de",
            "draft_data": _SAMPLE_DRAFT,
        },
    )
    assert res.status_code == 200
    assert res.json()["locale"] == "de"
    assert "'de'" in mock_call.await_args.args[0]

    bad = await bilingual_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "locale": "xx", "draft_data": _SAMPLE_DRAFT},
    )
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_empty_draft_body_rejected_before_ai_call(authed_client, monkeypatch):
    mock_call = AsyncMock()
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    res = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={
            "field": "meta_description",
            "title": "Only a title",
            "draft_data": {"content": [], "root": {"props": {}}},
        },
    )
    assert res.status_code == 422
    mock_call.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        ("ai_not_configured", 503),
        ("quota_exceeded", 402),
        ("invalid_output", 502),
        ("ai_error", 502),
    ],
)
async def test_ai_call_error_mapping(authed_client, monkeypatch, code, expected_status):
    monkeypatch.setattr("sm_ai.contracts.call", AsyncMock(side_effect=AiCallError(code)))

    res = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "draft_data": _SAMPLE_DRAFT},
    )
    assert res.status_code == expected_status
    assert res.json()["detail"] == code


@pytest.mark.asyncio
async def test_absent_sm_ai_returns_503_and_dependency_falls_back(authed_client, monkeypatch):
    monkeypatch.setattr(ai_seo, "ai_installed", lambda: False)
    dep = ai_seo.ai_request_dependency()
    assert dep.dependency is ai_seo._no_ai_charge

    res = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "draft_data": _SAMPLE_DRAFT},
    )
    assert res.status_code == 503
    assert res.json()["detail"] == "ai_not_configured"


@pytest.mark.asyncio
async def test_unauthenticated_refused(client, monkeypatch):
    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Suggested Title", model_name="fast-1")),
    )
    unauth = await client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "draft_data": _SAMPLE_DRAFT},
    )
    assert unauth.status_code == 401


@pytest.mark.asyncio
async def test_editor_allowed(editor_client, monkeypatch):
    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Suggested Title", model_name="fast-1")),
    )
    ok = await editor_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "draft_data": _SAMPLE_DRAFT},
    )
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_viewer_without_edit_permission_forbidden(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Suggested Title", model_name="fast-1")),
    )
    async for viewer in _client_fixture(
        tmp_path,
        requires_auth=True,
        csrf_protect=False,
        inject_user=True,
        user_roles=("viewer",),
        role_map={"viewer": []},
    ):
        denied = await viewer.post(
            "/api/pagebuilder/pages/suggest-seo",
            json={"field": "meta_title", "draft_data": _SAMPLE_DRAFT},
        )
        assert denied.status_code == 403


@pytest.mark.asyncio
async def test_csrf_required(csrf_client, monkeypatch):
    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Suggested Title", model_name="fast-1")),
    )
    res = await csrf_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "draft_data": _SAMPLE_DRAFT},
    )
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_tenant_isolation_on_page_id(tmp_path, monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from pagebuilder.models import Page, PageStatus
    from simple_module_db.scoping.tenancy import tenant_context

    from tests.support.app import _build_app

    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="Secret", model_name="fast-1")),
    )
    app, cleanup = await _build_app(
        tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
    )
    try:
        async with app.state.sm.db.session_factory() as session:
            with tenant_context("tenant-other"):
                other_page = Page(
                    tenant_id="tenant-other",
                    title="Other Tenant Page",
                    slug="other-tenant-page",
                    status=PageStatus.DRAFT,
                    draft_data=_SAMPLE_DRAFT,
                )
                session.add(other_page)
                await session.commit()
                await session.refresh(other_page)
                other_id = other_page.id

        # Request binds "default" tenant via bind_admin; tenant-other's page must 404.
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            res = await c.post(
                "/api/pagebuilder/pages/suggest-seo",
                json={"field": "meta_title", "page_id": other_id},
            )
            assert res.status_code == 404
    finally:
        await cleanup()
