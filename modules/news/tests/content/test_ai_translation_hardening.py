"""Hardening regression tests for news AI article draft translation jobs (#393)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from news import tasks as news_tasks
from news.content.translation import launch as news_launch
from news.content.translation import runner as news_runner
from news.content.translation.chunking import TranslationChunkOutput
from news.core.constants import MAX_TITLE_LEN, MAX_URL_LEN
from news.models import ArticleTranslationJob, NewsArticle
from news.web.endpoints.api import translation_jobs as news_ep
from simple_module_db import tenant_context

from tests.support.factories import make_article

pytestmark = pytest.mark.asyncio

API = "/api/news/articles"


async def _make_pair(editor_client) -> tuple[int, dict]:
    async with editor_client.db_state.session_factory() as db:
        source = await make_article(
            db,
            slug="release-notes",
            locale="en",
            title="Release notes",
            meta_description="See [notes](https://news.example/n1) and `cli_flag`.",
            draft_data={
                "content": [{"type": "Paragraph", "props": {"id": "p-1", "text": "Hello"}}],
                "root": {"props": {}},
            },
        )
    de = await editor_client.post(f"{API}/{source.id}/translations", json={"locale": "de"})
    assert de.status_code == 201, de.text
    return source.id, de.json()


def _enable_ai(monkeypatch: pytest.MonkeyPatch, *, eager: bool = False) -> None:
    monkeypatch.setattr(news_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(news_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(news_launch, "celery_eager", lambda: eager)
    monkeypatch.setattr(news_launch, "enqueue", lambda _t, _j: None)


def _echo_ai():
    async def _call(prompt, _output_type, **_kwargs):
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=[f"DE:{s}" for s in items]),
            model_name="chat-1",
        )

    return _call


async def test_news_conflict_detected_when_expected_updated_at_is_explicit_none(
    editor_client, bilingual, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_pair(editor_client)
    factory = editor_client.db_state.session_factory
    async with factory() as db:
        row = await db.get(NewsArticle, sibling["id"])
        assert row is not None
        row.updated_at = None
        db.add(row)
        await db.commit()

    _enable_ai(monkeypatch, eager=False)
    monkeypatch.setattr("sm_ai.contracts.call", _echo_ai())

    start = await editor_client.post(
        f"{API}/{sibling['id']}/translate-draft", json={"expected_updated_at": None}
    )
    assert start.status_code == 202
    job_id = start.json()["id"]

    # Concurrent edit sets updated_at to non-null.
    async with factory() as db:
        row = await db.get(NewsArticle, sibling["id"])
        assert row is not None
        row.title = "Edited by human"
        row.updated_at = datetime.now(UTC)
        db.add(row)
        await db.commit()

    res = await news_runner.run_translation_job_async(factory, tenant_id="default", job_id=job_id)
    assert res == "failed"

    poll = (await editor_client.get(f"{API}/{sibling['id']}/translation-jobs/{job_id}")).json()
    assert poll["error_code"] == "conflict"
    async with factory() as db:
        row = await db.get(NewsArticle, sibling["id"])
        assert row is not None and row.title == "Edited by human"


async def test_news_heartbeat_and_claimed_chunk_never_replayed(
    editor_client, bilingual, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_pair(editor_client)
    _enable_ai(monkeypatch, eager=False)
    monkeypatch.setattr(news_runner, "HEARTBEAT_INTERVAL_SECONDS", 0.02)

    factory = editor_client.db_state.session_factory
    start = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    job_id = start.json()["id"]

    seen_leases: list[datetime | None] = []

    async def _slow_call(prompt, _output_type, **_kwargs):
        async with factory() as db:
            row = await db.get(ArticleTranslationJob, job_id)
            assert row is not None
            seen_leases.append(row.lease_expires_at)
        await asyncio.sleep(0.07)
        async with factory() as db:
            row = await db.get(ArticleTranslationJob, job_id, populate_existing=True)
            assert row is not None
            seen_leases.append(row.lease_expires_at)
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=items), model_name="chat-1"
        )

    monkeypatch.setattr("sm_ai.contracts.call", _slow_call)
    assert (
        await news_runner.run_translation_job_async(factory, tenant_id="default", job_id=job_id)
        == "done"
    )
    assert seen_leases[0] is not None and seen_leases[1] is not None
    assert seen_leases[1] > seen_leases[0]

    # Crash after claim -> replay fails with chunk_interrupted and zero provider calls.
    start2 = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    job2_id = start2.json()["id"]
    async with factory() as db:
        row = await db.get(ArticleTranslationJob, job2_id)
        assert row is not None
        chunks = list(row.chunks_payload)
        chunks[0] = {**chunks[0], "claimed": True}
        row.chunks_payload = chunks
        row.status = "running"
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=10)
        db.add(row)
        await db.commit()

    called = False

    async def _should_not_call(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("Provider must not be called")

    monkeypatch.setattr("sm_ai.contracts.call", _should_not_call)
    assert (
        await news_runner.run_translation_job_async(factory, tenant_id="default", job_id=job2_id)
        == "failed"
    )
    assert not called
    poll2 = (await editor_client.get(f"{API}/{sibling['id']}/translation-jobs/{job2_id}")).json()
    assert poll2["error_code"] == "chunk_interrupted"


def test_news_task_rejects_mismatched_bound_tenant() -> None:
    with tenant_context("tenant_a"), pytest.raises(RuntimeError, match="already bound"):
        news_tasks.translate_draft("tenant_b", 1)


async def test_news_published_target_refused_and_mutated_markdown_rejected(
    editor_client, bilingual, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_pair(editor_client)
    _enable_ai(monkeypatch, eager=True)

    async def _mutating_ai(prompt, _output_type, **_kwargs):
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        mutated = [s.replace("[[CODE_0]]", "`evil_cmd`") for s in items]
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=mutated), model_name="chat-1"
        )

    monkeypatch.setattr("sm_ai.contracts.call", _mutating_ai)
    bad = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert bad.status_code == 202
    assert bad.json()["status"] == "failed"
    assert bad.json()["error_code"] == "invalid_output"

    # Submitting for review refuses translate-draft with 409 non_draft_target.
    sub = await editor_client.post(f"{API}/{sibling['id']}/submit")
    assert sub.status_code == 200
    sub_refused = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert sub_refused.status_code == 409
    assert sub_refused.json()["detail"] == "non_draft_target"

    pub = await editor_client.post(f"{API}/{sibling['id']}/publish")
    assert pub.status_code == 200
    refused = await editor_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "published_target"


async def test_news_purge_cleans_up_jobs_and_clamps_metadata(
    editor_client, bilingual, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id, sibling = await _make_pair(editor_client)
    _enable_ai(monkeypatch, eager=True)

    async def _long_meta_ai(prompt, _output_type, **_kwargs):
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        return SimpleNamespace(
            output=TranslationChunkOutput(
                translations=[f"{'Y' * 700} {s}" if i < 2 else s for i, s in enumerate(items)]
            ),
            model_name="chat-1",
        )

    monkeypatch.setattr("sm_ai.contracts.call", _long_meta_ai)
    res = await editor_client.post(
        f"{API}/{sibling['id']}/translate-draft", json={"source_article_id": source_id}
    )
    assert res.status_code == 202
    assert res.json()["status"] == "completed"
    job_id = res.json()["id"]

    factory = editor_client.db_state.session_factory
    async with factory() as db:
        updated = await db.get(NewsArticle, sibling["id"])
        assert updated is not None
        assert len(updated.title) == MAX_TITLE_LEN
        assert updated.meta_description is not None
        assert len(updated.meta_description) == MAX_URL_LEN

    fks = {fk.parent.name: fk.ondelete for fk in ArticleTranslationJob.__table__.foreign_keys}
    assert fks == {"article_id": "CASCADE", "source_article_id": "SET NULL"}

    assert (await editor_client.post(f"{API}/{source_id}/trash")).status_code == 204
    assert (await editor_client.delete(f"{API}/{source_id}/purge")).status_code == 204
    async with factory() as db:
        row = await db.get(ArticleTranslationJob, job_id)
        assert row is not None and row.source_article_id is None

    assert (await editor_client.post(f"{API}/{sibling['id']}/trash")).status_code == 204
    assert (await editor_client.delete(f"{API}/{sibling['id']}/purge")).status_code == 204
    async with factory() as db:
        assert await db.get(ArticleTranslationJob, job_id) is None
