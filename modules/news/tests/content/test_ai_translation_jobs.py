"""Integration tests for news AI article draft translation jobs (#393)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from news.content.translation import chunking as news_chunking
from news.content.translation import launch as news_launch
from news.content.translation.chunking import TranslationChunkOutput
from news.content.translation.runner import run_translation_job_async
from news.models import ArticleStatus, ArticleTranslationJob, NewsArticle
from news.web.endpoints.api import translation_jobs as news_ep
from sm_ai.contracts import AiCallError

from tests.support.app import ROLE_EDITOR
from tests.support.factories import make_article
from tests.support.stub_auth import stub_user
from tests.support.tenant_app import ARTICLES, as_tenant, create_article, multi_client

pytestmark = pytest.mark.asyncio

API = "/api/news/articles"


async def _make_bilingual_articles(editor_client) -> tuple[int, dict]:
    draft_data = {
        "content": [
            {
                "type": "Paragraph",
                "props": {
                    "id": "p-1",
                    "text": "First paragraph",
                },
            },
            {
                "type": "Image",
                "props": {
                    "id": "img-1",
                    "src": "https://cdn.example/pic.jpg",
                    "alt": "Nice view",
                    "caption": "Mountain sunrise",
                },
            },
        ],
        "root": {"props": {}},
    }
    async with editor_client.db_state.session_factory() as db:
        source = await make_article(
            db,
            slug="launch",
            locale="en",
            title="Launch day",
            meta_description="We are live",
            draft_data=draft_data,
        )
    de_res = await editor_client.post(f"{API}/{source.id}/translations", json={"locale": "de"})
    assert de_res.status_code == 201, de_res.text
    return source.id, de_res.json()


def _fake_ai_call(calls: list[dict]):
    async def _call(prompt, output_type, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        raw = prompt.split("Input strings:\n", 1)[1]
        items = json.loads(raw)
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=[f"DE:{s}" for s in items]),
            model_name="test-chat-model",
        )

    return _call


async def test_multi_chunk_article_translation_stays_draft_with_unique_keys(
    editor_client, bilingual, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_bilingual_articles(editor_client)
    calls: list[dict] = []

    monkeypatch.setattr(news_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(news_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(news_ep, "resolve_billing_subject", lambda _req, _t: "user:99")
    monkeypatch.setattr("sm_ai.contracts.call", _fake_ai_call(calls))

    orig_chunk = news_chunking.chunk_entries
    monkeypatch.setattr(
        "news.web.endpoints.api.translation_jobs.chunk_entries",
        lambda strings, paths, *, job_id: orig_chunk(
            strings, paths, job_id=job_id, max_items=2, max_chars=200
        ),
    )

    resp = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["status"] == "completed"
    assert job["total_chunks"] >= 2
    assert job["completed_chunks"] == job["total_chunks"]

    keys = [c["idempotency_key"] for c in calls]
    assert len(keys) == job["total_chunks"]
    assert len(set(keys)) == len(keys)
    assert all(c["billing_subject"] == "user:99" and c["tenant_id"] == "user:99" for c in calls)

    async with editor_client.db_state.session_factory() as db:
        updated = await db.get(NewsArticle, sibling["id"])
        assert updated is not None
        assert updated.status == ArticleStatus.DRAFT
        assert updated.published_data is None
        assert updated.title == "DE:Launch day"
        assert updated.meta_description == "DE:We are live"
        assert updated.draft_data["content"][0]["props"]["text"] == "DE:First paragraph"
        assert updated.draft_data["content"][1]["props"]["src"] == "https://cdn.example/pic.jpg"
        assert updated.draft_data["content"][1]["props"]["alt"] == "DE:Nice view"


async def test_cas_replay_safety_for_article_translation_job(
    editor_client, bilingual, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_bilingual_articles(editor_client)
    calls: list[dict] = []

    monkeypatch.setattr(news_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(news_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(news_launch, "celery_eager", lambda: False)
    monkeypatch.setattr(news_launch, "enqueue", lambda _t, _j: None)
    monkeypatch.setattr("sm_ai.contracts.call", _fake_ai_call(calls))

    resp = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    factory = editor_client.db_state.session_factory

    now = datetime.now(UTC)
    async with factory() as db:
        row = await db.get(ArticleTranslationJob, job_id)
        assert row is not None
        row.status = "running"
        row.lease_expires_at = now + timedelta(seconds=60)
        db.add(row)
        await db.commit()

    res = await run_translation_job_async(factory, tenant_id="default", job_id=job_id, now=now)
    assert res == "busy"
    assert calls == []

    after_lease = now + timedelta(seconds=120)
    res = await run_translation_job_async(
        factory, tenant_id="default", job_id=job_id, now=after_lease
    )
    assert res == "done"
    assert len(calls) == 1

    # Redelivery after completion makes zero additional provider calls.
    res = await run_translation_job_async(
        factory, tenant_id="default", job_id=job_id, now=after_lease
    )
    assert res == "done"
    assert len(calls) == 1


async def test_absent_ai_returns_503_for_news(
    editor_client, bilingual, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_bilingual_articles(editor_client)
    monkeypatch.setattr(news_ep, "ai_installed", lambda: False)

    resp = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 503
    assert resp.json()["detail"] == "ai_not_configured"


@pytest.mark.parametrize(
    ("exc", "expected_code"),
    [
        (AiCallError("quota_exceeded"), "quota_exceeded"),
        (AiCallError("invalid_output"), "invalid_output"),
        (RuntimeError("unexpected"), "ai_error"),
    ],
)
async def test_news_ai_call_errors_map_to_failed_job_code(
    editor_client,
    bilingual,
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
    expected_code: str,
) -> None:
    _, sibling = await _make_bilingual_articles(editor_client)
    monkeypatch.setattr(news_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(news_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr("sm_ai.contracts.call", AsyncMock(side_effect=exc))

    resp = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 202
    job = resp.json()
    assert job["status"] == "failed"
    assert job["error_code"] == expected_code


@pytest.mark.unbound_tenant
async def test_news_tenant_isolation_on_trigger_and_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(news_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(news_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(news_launch, "celery_eager", lambda: False)
    monkeypatch.setattr(news_launch, "enqueue", lambda _t, _j: None)

    acme, globex = as_tenant("acme"), as_tenant("globex")
    async for client in multi_client(stub_user((ROLE_EDITOR,))):
        article = await create_article(client, acme, slug="hello", title="Hello")
        start = await client.post(
            f"{ARTICLES}/{article['id']}/translate-draft", headers=acme, json={}
        )
        assert start.status_code == 202, start.text
        job_id = start.json()["id"]

        cross_start = await client.post(
            f"{ARTICLES}/{article['id']}/translate-draft", headers=globex, json={}
        )
        assert cross_start.status_code == 404

        cross_poll = await client.get(
            f"{ARTICLES}/{article['id']}/translation-jobs/{job_id}", headers=globex
        )
        assert cross_poll.status_code == 404

        own_poll = await client.get(
            f"{ARTICLES}/{article['id']}/translation-jobs/{job_id}", headers=acme
        )
        assert own_poll.status_code == 200
        assert own_poll.json()["id"] == job_id
