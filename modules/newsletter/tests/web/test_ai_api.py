"""HTTP tests for ``/api/newsletter/ai/*`` (subject/preheader & digest drafting)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from simple_module_hosting.auth.csrf import CSRF_HEADER
from sm_ai.contracts import AiCallError, AiCallResult
from sm_newsletter.ai import client as ai_client
from sm_newsletter.core import constants

from tests.support.app import build_app
from tests.support.news_seed import change_article, seed_article
from tests.support.records_seed import seed_list

API = constants.ROUTE_PREFIX_API
SUGGEST = f"{API}/ai/suggest-subject"
DRAFT = f"{API}/ai/draft-from-articles"
VIEW = {"x-perms": constants.PERM_VIEW}
EDIT = {"x-perms": f"{constants.PERM_VIEW},{constants.PERM_EDIT}"}

SAMPLE_BODY = [
    {"type": "Heading", "props": {"id": "h1", "text": "Autumn Product Update", "level": "1"}},
    {
        "type": "RichText",
        "props": {"id": "r1", "html": "<p>Faster exports and improved search are now live.</p>"},
    },
]


@pytest_asyncio.fixture
async def built():
    app, state = await build_app()
    await seed_list(state, "default")
    yield app, state
    await state.engine.dispose()


@pytest_asyncio.fixture
async def client(built):
    app, _ = built
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


def _mount_news(app: Any) -> None:
    app.state.news = SimpleNamespace()


def _fake_contracts(handler: Any) -> SimpleNamespace:
    return SimpleNamespace(call=handler, AiCallError=AiCallError, RequiresAiRequest=lambda: None)


async def test_suggest_subject_happy_path_and_no_db_mutation(client, monkeypatch):
    # Create a campaign to verify suggesting never mutates its revision or fields.
    created = (
        await client.post(
            f"{API}/campaigns",
            json={"name": "Oct", "list_type_key": "news", "subject": "Original"},
            headers=EDIT,
        )
    ).json()
    captured: dict[str, Any] = {}

    async def fake_call(instruction: str, output_type: type[Any], **kwargs: Any):
        captured["instruction"] = instruction
        captured["kwargs"] = kwargs
        return AiCallResult(
            output=output_type(
                subject="Autumn Update:\r\nFaster Exports {{first_name}}",
                preheader="See what shipped this month.\nNew search tools.",
            ),
            model_name="test-fast-model",
        )

    monkeypatch.setattr(ai_client, "_load_contracts", lambda: _fake_contracts(fake_call))

    res = await client.post(
        SUGGEST,
        json={"body": SAMPLE_BODY, "subject": "Original", "preheader": ""},
        headers=EDIT,
    )
    assert res.status_code == 200, res.text
    assert res.headers.get("cache-control") == "private, no-store"
    data = res.json()
    assert data["subject"] == "Autumn Update: Faster Exports first_name"
    assert data["preheader"] == "See what shipped this month. New search tools."
    assert data["model"] == "test-fast-model"

    assert captured["kwargs"]["tier"] == "fast"
    assert captured["kwargs"]["source"] == "newsletter:suggest_subject"
    assert "request_charge" in captured["kwargs"]
    # Only campaign content is sent, never subscriber/list metadata.
    assert "Autumn Product Update" in captured["instruction"]
    assert "Faster exports" in captured["instruction"]
    assert "u@example.com" not in captured["instruction"]

    # Campaign in DB is completely untouched.
    after = (await client.get(f"{API}/campaigns/{created['id']}", headers=VIEW)).json()
    assert after["revision"] == created["revision"]
    assert after["subject"] == "Original"


async def test_suggest_subject_empty_and_invalid_body(client, monkeypatch):
    called = False

    async def fail_if_called(*args: Any, **kwargs: Any):
        nonlocal called
        called = True
        raise AssertionError("AI must not be called for empty/invalid bodies")

    monkeypatch.setattr(ai_client, "_load_contracts", lambda: _fake_contracts(fail_if_called))

    res = await client.post(SUGGEST, json={"body": []}, headers=EDIT)
    assert (res.status_code, res.json()["code"]) == (422, "empty_campaign")

    res = await client.post(
        SUGGEST, json={"body": [{"type": "Spacer", "props": {"id": "s1"}}]}, headers=EDIT
    )
    assert (res.status_code, res.json()["code"]) == (422, "empty_campaign")

    res = await client.post(SUGGEST, json={"body": "not-a-list"}, headers=EDIT)
    assert (res.status_code, res.json()["code"]) == (422, "invalid_body")
    assert not called


@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        ("ai_not_configured", 503),
        ("quota_exceeded", 402),
        ("invalid_output", 502),
        ("ai_error", 502),
    ],
)
async def test_suggest_subject_maps_ai_call_errors(client, monkeypatch, code, expected_status):
    async def failing_call(*args: Any, **kwargs: Any):
        raise AiCallError(code)

    monkeypatch.setattr(ai_client, "_load_contracts", lambda: _fake_contracts(failing_call))

    res = await client.post(SUGGEST, json={"body": SAMPLE_BODY}, headers=EDIT)
    assert res.status_code == expected_status
    assert res.json()["detail"] == code


async def test_suggest_subject_absent_sm_ai_returns_503(client, monkeypatch):
    monkeypatch.setattr(ai_client, "ai_available", lambda: False)
    dep = ai_client.ai_request_dependency()
    assert dep.dependency is ai_client._unmetered

    res = await client.post(SUGGEST, json={"body": SAMPLE_BODY}, headers=EDIT)
    assert res.status_code == 503
    assert res.json()["detail"] == "ai_not_configured"


async def test_draft_from_articles_happy_path_and_no_db_mutation(client, built, monkeypatch):
    app, state = built
    _mount_news(app)
    a1 = await seed_article(
        state, "default", title="Climate Report", slug="climate", excerpt="Key findings."
    )
    a2 = await seed_article(
        state, "default", title="New Dataset", slug="dataset", excerpt="Open access data."
    )
    created = (
        await client.post(
            f"{API}/campaigns",
            json={"name": "Digest", "list_type_key": "news"},
            headers=EDIT,
        )
    ).json()
    captured: dict[str, Any] = {}

    async def fake_call(instruction: str, output_type: type[Any], **kwargs: Any):
        captured.update(instruction=instruction, kwargs=kwargs)
        return AiCallResult(
            output=output_type(
                subject="Monthly Research Digest",
                preheader="Climate insights and open datasets inside.",
                heading="This Month's Highlights",
                intro="Welcome to our monthly wrap-up.\n\nHere are two stories to read.",
            ),
            model_name="test-fast-model",
        )

    monkeypatch.setattr(ai_client, "_load_contracts", lambda: _fake_contracts(fake_call))

    res = await client.post(
        DRAFT, json={"article_ids": [a1, a2, a1], "tone": "Warm editorial"}, headers=EDIT
    )
    assert res.status_code == 200, res.text
    assert res.headers.get("cache-control") == "private, no-store"
    data = res.json()
    assert data["subject"] == "Monthly Research Digest"
    assert data["preheader"] == "Climate insights and open datasets inside."
    assert "monthly wrap-up" in data["intro"]
    assert data["model"] == "test-fast-model"

    blocks = data["blocks"]
    assert [b["type"] for b in blocks] == ["Heading", "RichText", "ArticleCard", "ArticleCard"]
    assert blocks[0]["props"]["text"] == "This Month's Highlights"
    assert "<p>Welcome to our monthly wrap-up.</p>" in blocks[1]["props"]["html"]
    assert [blocks[2]["props"]["source_id"], blocks[3]["props"]["source_id"]] == [a1, a2]
    assert blocks[2]["props"]["title"] == "Climate Report"
    assert blocks[3]["props"]["title"] == "New Dataset"

    assert captured["kwargs"]["tier"] == "fast"
    assert captured["kwargs"]["source"] == "newsletter:draft_from_articles"
    assert "Climate Report" in captured["instruction"]
    assert "New Dataset" in captured["instruction"]
    assert "Warm editorial" in captured["instruction"]
    assert "u@example.com" not in captured["instruction"]

    # Campaign in DB was not modified.
    after = (await client.get(f"{API}/campaigns/{created['id']}", headers=VIEW)).json()
    assert after["revision"] == created["revision"]
    assert after["body"] == []


@pytest.mark.unbound_tenant
async def test_draft_from_articles_rejects_unavailable_missing_unpublished_and_foreign(monkeypatch):
    app, state = await build_app(multi=True)
    called = False

    async def fail_if_called(*args: Any, **kwargs: Any):
        nonlocal called
        called = True
        raise AssertionError("AI must not run when article validation fails")

    monkeypatch.setattr(ai_client, "_load_contracts", lambda: _fake_contracts(fail_if_called))

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            headers = {**EDIT, "x-tenant": "org-a"}
            # News module not mounted -> 409 integration_unavailable
            res = await client.post(DRAFT, json={"article_ids": [1]}, headers=headers)
            assert (res.status_code, res.json()["code"]) == (409, "integration_unavailable")

            _mount_news(app)
            unpublished = await seed_article(state, "org-a", title="Draft Only", slug="draft-only")
            await change_article(state, "org-a", unpublished, status="draft")
            foreign = await seed_article(state, "org-b", title="Secret Org", slug="secret-org")

            for bad_id in (999999, unpublished, foreign):
                res = await client.post(DRAFT, json={"article_ids": [bad_id]}, headers=headers)
                assert (res.status_code, res.json()["code"]) == (404, "not_found")

            res = await client.post(DRAFT, json={"article_ids": []}, headers=headers)
            assert (res.status_code, res.json()["code"]) == (422, "invalid_campaign")

            assert not called
    finally:
        await state.engine.dispose()


@pytest.mark.unbound_tenant
async def test_permissions_csrf_and_multi_tenant_isolation():
    app, state = await build_app(multi=True, session=True)
    _mount_news(app)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            tok = (await c.get("/token")).json()["token"]
            csrf = {CSRF_HEADER: tok}

            # Missing CSRF -> 403
            res = await c.post(
                SUGGEST, json={"body": SAMPLE_BODY}, headers={**EDIT, "x-tenant": "org-a"}
            )
            assert res.status_code == 403
            assert "CSRF" in res.json()["detail"]

            # Missing tenant in multi-tenant mode -> 403 tenant_required
            res = await c.post(SUGGEST, json={"body": SAMPLE_BODY}, headers={**EDIT, **csrf})
            assert (res.status_code, res.json()["code"]) == (403, "tenant_required")

            # View-only permission -> 403
            view_h = {**VIEW, **csrf, "x-tenant": "org-a"}
            r1 = await c.post(SUGGEST, json={"body": SAMPLE_BODY}, headers=view_h)
            r2 = await c.post(DRAFT, json={"article_ids": [1]}, headers=view_h)
            assert (r1.status_code, r2.status_code) == (403, 403)
    finally:
        await state.engine.dispose()
