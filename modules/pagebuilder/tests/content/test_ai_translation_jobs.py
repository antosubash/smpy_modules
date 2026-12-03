"""Integration tests for pagebuilder AI draft translation jobs (#393)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from pagebuilder.content.translation import chunking as pb_chunking
from pagebuilder.content.translation import launch as pb_launch
from pagebuilder.content.translation.chunking import TranslationChunkOutput
from pagebuilder.content.translation.runner import run_translation_job_async
from pagebuilder.models import Page, PageStatus, PageTranslationJob
from pagebuilder.web.endpoints.api import translation_jobs as pb_ep
from sm_ai.contracts import AiCallError

from tests.support.tenant_app import create_page as create_tenant_page
from tests.support.tenant_app import multi_client

pytestmark = pytest.mark.asyncio

API = "/api/pagebuilder/pages"


async def _make_bilingual_pair(client: AsyncClient) -> tuple[dict, dict]:
    draft_data = {
        "content": [
            {
                "type": "Hero",
                "props": {
                    "id": "hero-1",
                    "heading": "Hello world",
                    "subtext": "Second paragraph",
                    "buttonLabel": "Learn more",
                    "buttonHref": "/docs",
                },
            }
        ],
        "root": {"props": {}},
    }
    en_res = await client.post(
        API,
        json={
            "title": "About us",
            "slug": "about",
            "locale": "en",
            "meta_title": "About Acme",
            "meta_description": "Our story",
            "draft_data": draft_data,
        },
    )
    assert en_res.status_code == 201, en_res.text
    source = en_res.json()

    de_res = await client.post(f"{API}/{source['id']}/translations", json={"locale": "de"})
    assert de_res.status_code == 201, de_res.text
    return source, de_res.json()


def _fake_ai_call(calls: list[dict]):
    async def _call(prompt, output_type, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        import json

        raw = prompt.split("Input strings:\n", 1)[1]
        items = json.loads(raw)
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=[f"DE:{s}" for s in items]),
            model_name="test-chat-model",
        )

    return _call


async def test_multi_chunk_translation_keeps_sibling_draft_and_uses_unique_keys(
    bilingual_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_bilingual_pair(bilingual_client)
    calls: list[dict] = []

    monkeypatch.setattr(pb_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(pb_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(pb_ep, "resolve_billing_subject", lambda _req, _t: "user:42")
    monkeypatch.setattr("sm_ai.contracts.call", _fake_ai_call(calls))

    orig_chunk = pb_chunking.chunk_entries
    monkeypatch.setattr(
        "pagebuilder.web.endpoints.api.translation_jobs.chunk_entries",
        lambda strings, paths, *, job_id: orig_chunk(
            strings, paths, job_id=job_id, max_items=2, max_chars=200
        ),
    )

    resp = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["status"] == "completed"
    assert job["total_chunks"] >= 2
    assert job["completed_chunks"] == job["total_chunks"]
    assert job["model_name"] == "test-chat-model"

    # Unique per-chunk idempotency keys and per-user billing subject.
    keys = [c["idempotency_key"] for c in calls]
    assert len(keys) == job["total_chunks"]
    assert len(set(keys)) == len(keys)
    assert all(c["billing_subject"] == "user:42" and c["tenant_id"] == "user:42" for c in calls)

    # Sibling draft is translated, links/ids untouched, and status stays draft.
    page_resp = await bilingual_client.get(f"{API}/{sibling['id']}")
    assert page_resp.status_code == 200
    updated = page_resp.json()
    assert updated["status"] == PageStatus.DRAFT.value
    assert updated["title"] == "DE:About us"
    hero = updated["draft_data"]["content"][0]["props"]
    assert hero["heading"] == "DE:Hello world"
    assert hero["buttonHref"] == "/docs"
    assert hero["id"] == "hero-1"

    # Polling the completed job returns the same status.
    poll = await bilingual_client.get(f"{API}/{sibling['id']}/translation-jobs/{job['id']}")
    assert poll.status_code == 200
    assert poll.json()["status"] == "completed"


async def test_cas_replay_safety_skips_completed_and_leased_jobs(
    bilingual_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_bilingual_pair(bilingual_client)
    calls: list[dict] = []

    monkeypatch.setattr(pb_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(pb_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(pb_launch, "celery_eager", lambda: False)
    monkeypatch.setattr(pb_launch, "enqueue", lambda _t, _j: None)
    monkeypatch.setattr("sm_ai.contracts.call", _fake_ai_call(calls))

    resp = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    factory = bilingual_client._transport.app.state.sm.db.session_factory  # type: ignore[union-attr]

    # Simulate an active lease held by another worker -> returns "busy", zero AI calls.
    now = datetime.now(UTC)
    async with factory() as db:
        row = await db.get(PageTranslationJob, job_id)
        assert row is not None
        row.status = "running"
        row.lease_expires_at = now + timedelta(seconds=60)
        db.add(row)
        await db.commit()

    res = await run_translation_job_async(factory, tenant_id="default", job_id=job_id, now=now)
    assert res == "busy"
    assert calls == []

    # After lease expires, runner completes the job once; redelivery makes zero calls.
    after_lease = now + timedelta(seconds=120)
    res = await run_translation_job_async(
        factory, tenant_id="default", job_id=job_id, now=after_lease
    )
    assert res == "done"
    first_count = len(calls)
    assert first_count == 1

    res = await run_translation_job_async(
        factory, tenant_id="default", job_id=job_id, now=after_lease
    )
    assert res == "done"
    assert len(calls) == first_count


async def test_absent_ai_returns_503(
    bilingual_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_bilingual_pair(bilingual_client)
    monkeypatch.setattr(pb_ep, "ai_installed", lambda: False)

    resp = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 503
    assert resp.json()["detail"] == "ai_not_configured"


@pytest.mark.parametrize(
    ("exc", "expected_code"),
    [
        (AiCallError("quota_exceeded"), "quota_exceeded"),
        (AiCallError("ai_not_configured"), "ai_not_configured"),
        (RuntimeError("boom"), "ai_error"),
    ],
)
async def test_ai_call_errors_map_to_failed_job_code(
    bilingual_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
    expected_code: str,
) -> None:
    _, sibling = await _make_bilingual_pair(bilingual_client)
    monkeypatch.setattr(pb_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(pb_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr("sm_ai.contracts.call", AsyncMock(side_effect=exc))

    resp = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert resp.status_code == 202
    job = resp.json()
    assert job["status"] == "failed"
    assert job["error_code"] == expected_code


@pytest.mark.unbound_tenant
async def test_tenant_isolation_on_trigger_and_poll(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pb_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(pb_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(pb_launch, "celery_eager", lambda: False)
    monkeypatch.setattr(pb_launch, "enqueue", lambda _t, _j: None)

    acme = {"x-tenant": "acme"}
    beta = {"x-tenant": "beta"}

    async for client in multi_client(tmp_path, settings={"content_locales": ["en", "de"]}):
        page = await create_tenant_page(client, acme, slug="about", title="About")
        start = await client.post(f"{API}/{page['id']}/translate-draft", headers=acme, json={})
        assert start.status_code == 202, start.text
        job_id = start.json()["id"]

        # Another tenant cannot trigger or poll acme's page or job.
        cross_start = await client.post(
            f"{API}/{page['id']}/translate-draft", headers=beta, json={}
        )
        assert cross_start.status_code == 404

        cross_poll = await client.get(
            f"{API}/{page['id']}/translation-jobs/{job_id}", headers=beta
        )
        assert cross_poll.status_code == 404

        own_poll = await client.get(
            f"{API}/{page['id']}/translation-jobs/{job_id}", headers=acme
        )
        assert own_poll.status_code == 200
        assert own_poll.json()["id"] == job_id
        assert Page.__tablename__ == "pagebuilder_pages"
