"""Hardening regression tests for pagebuilder AI draft translation jobs (#393)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from pagebuilder import tasks as pb_tasks
from pagebuilder.content.translation import launch as pb_launch
from pagebuilder.content.translation import runner as pb_runner
from pagebuilder.content.translation.chunking import TranslationChunkOutput
from pagebuilder.models import PageTranslationJob
from pagebuilder.web.endpoints.api import translation_jobs as pb_ep
from simple_module_db import tenant_context

pytestmark = pytest.mark.asyncio

API = "/api/pagebuilder/pages"


async def _make_pair(client: AsyncClient) -> tuple[dict, dict]:
    en = await client.post(
        API,
        json={
            "title": "Guide",
            "slug": "guide",
            "locale": "en",
            "meta_title": "Guide meta",
            "meta_description": "See [docs](https://docs.example/a) and `run_cmd`.",
            "draft_data": {
                "content": [
                    {"type": "Paragraph", "props": {"id": "p-1", "text": "Hello world"}}
                ],
                "root": {"props": {}},
            },
        },
    )
    assert en.status_code == 201, en.text
    source = en.json()
    de = await client.post(f"{API}/{source['id']}/translations", json={"locale": "de"})
    assert de.status_code == 201, de.text
    return source, de.json()


def _enable_ai(monkeypatch: pytest.MonkeyPatch, *, eager: bool = False) -> None:
    monkeypatch.setattr(pb_ep, "ai_installed", lambda: True)
    monkeypatch.setattr(pb_ep, "ai_chat_ready", lambda: True)
    monkeypatch.setattr(pb_launch, "celery_eager", lambda: eager)
    monkeypatch.setattr(pb_launch, "enqueue", lambda _t, _j: None)


def _echo_ai():
    async def _call(prompt, _output_type, **_kwargs):
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=[f"DE:{s}" for s in items]),
            model_name="chat-1",
        )

    return _call


async def test_conflict_detected_when_expected_updated_at_is_explicit_none(
    bilingual_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_pair(bilingual_client)
    assert sibling["updated_at"] is None
    _enable_ai(monkeypatch, eager=False)
    monkeypatch.setattr("sm_ai.contracts.call", _echo_ai())

    start = await bilingual_client.post(
        f"{API}/{sibling['id']}/translate-draft", json={"expected_updated_at": None}
    )
    assert start.status_code == 202
    job_id = start.json()["id"]

    # Concurrent edit moves updated_at from NULL to a timestamp.
    edit = await bilingual_client.put(
        f"{API}/{sibling['id']}", json={"title": "Edited by human"}
    )
    assert edit.status_code == 200

    factory = bilingual_client._transport.app.state.sm.db.session_factory  # type: ignore[union-attr]
    res = await pb_runner.run_translation_job_async(factory, tenant_id="default", job_id=job_id)
    assert res == "failed"

    poll = (await bilingual_client.get(f"{API}/{sibling['id']}/translation-jobs/{job_id}")).json()
    assert poll["status"] == "failed"
    assert poll["error_code"] == "conflict"
    page_after = (await bilingual_client.get(f"{API}/{sibling['id']}")).json()
    assert page_after["title"] == "Edited by human"


async def test_lease_heartbeat_extends_lease_and_claimed_chunk_is_never_replayed(
    bilingual_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_pair(bilingual_client)
    _enable_ai(monkeypatch, eager=False)
    monkeypatch.setattr(pb_runner, "HEARTBEAT_INTERVAL_SECONDS", 0.02)

    factory = bilingual_client._transport.app.state.sm.db.session_factory  # type: ignore[union-attr]
    start = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    job_id = start.json()["id"]

    seen_leases: list[datetime | None] = []

    async def _slow_call(prompt, _output_type, **_kwargs):
        async with factory() as db:
            row = await db.get(PageTranslationJob, job_id)
            assert row is not None
            seen_leases.append(row.lease_expires_at)
        await asyncio.sleep(0.07)
        async with factory() as db:
            row = await db.get(PageTranslationJob, job_id, populate_existing=True)
            assert row is not None
            seen_leases.append(row.lease_expires_at)
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=items), model_name="chat-1"
        )

    monkeypatch.setattr("sm_ai.contracts.call", _slow_call)
    assert (
        await pb_runner.run_translation_job_async(factory, tenant_id="default", job_id=job_id)
        == "done"
    )
    assert seen_leases[0] is not None and seen_leases[1] is not None
    assert seen_leases[1] > seen_leases[0]

    # Now simulate a crash after chunk 0 was claimed (not recorded in translated_chunks).
    start2 = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    job2_id = start2.json()["id"]
    async with factory() as db:
        row = await db.get(PageTranslationJob, job2_id)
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
        raise AssertionError("Provider must not be called for already-claimed chunk")

    monkeypatch.setattr("sm_ai.contracts.call", _should_not_call)
    assert (
        await pb_runner.run_translation_job_async(factory, tenant_id="default", job_id=job2_id)
        == "failed"
    )
    assert not called
    poll2 = (await bilingual_client.get(f"{API}/{sibling['id']}/translation-jobs/{job2_id}")).json()
    assert poll2["error_code"] == "chunk_interrupted"


def test_task_rejects_mismatched_bound_tenant() -> None:
    with tenant_context("tenant_a"), pytest.raises(RuntimeError, match="already bound"):
        pb_tasks.translate_draft("tenant_b", 1)


async def test_published_target_refused_and_mutated_markdown_rejected(
    bilingual_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sibling = await _make_pair(bilingual_client)
    _enable_ai(monkeypatch, eager=True)

    # Mutated Markdown URL placeholder fails with invalid_output.
    async def _mutating_ai(prompt, _output_type, **_kwargs):
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        mutated = [s.replace("[[URL_0]]", "https://evil.example") for s in items]
        return SimpleNamespace(
            output=TranslationChunkOutput(translations=mutated), model_name="chat-1"
        )

    monkeypatch.setattr("sm_ai.contracts.call", _mutating_ai)
    bad = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert bad.status_code == 202
    assert bad.json()["status"] == "failed"
    assert bad.json()["error_code"] == "invalid_output"

    # Submitting for review refuses translate-draft with 409 non_draft_target.
    sub = await bilingual_client.post(f"{API}/{sibling['id']}/submit")
    assert sub.status_code == 200
    sub_refused = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert sub_refused.status_code == 409
    assert sub_refused.json()["detail"] == "non_draft_target"

    # Publishing the sibling makes translate-draft return 409 published_target.
    pub = await bilingual_client.post(f"{API}/{sibling['id']}/publish")
    assert pub.status_code == 200
    refused = await bilingual_client.post(f"{API}/{sibling['id']}/translate-draft", json={})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "published_target"


async def test_purge_cleans_up_translation_jobs_and_metadata_clamps(
    bilingual_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, sibling = await _make_pair(bilingual_client)
    _enable_ai(monkeypatch, eager=True)

    # Oversized metadata strings (>300/200/500) are clamped cleanly without DB errors.
    async def _long_meta_ai(prompt, _output_type, **_kwargs):
        items = json.loads(prompt.split("Input strings:\n", 1)[1])
        return SimpleNamespace(
            output=TranslationChunkOutput(
                translations=[f"{'X' * 600} {s}" if i < 3 else s for i, s in enumerate(items)]
            ),
            model_name="chat-1",
        )

    monkeypatch.setattr("sm_ai.contracts.call", _long_meta_ai)
    res = await bilingual_client.post(
        f"{API}/{sibling['id']}/translate-draft", json={"source_page_id": source["id"]}
    )
    assert res.status_code == 202
    assert res.json()["status"] == "completed"
    job_id = res.json()["id"]

    updated = (await bilingual_client.get(f"{API}/{sibling['id']}")).json()
    assert len(updated["title"]) == 300
    assert len(updated["meta_title"]) == 200
    assert len(updated["meta_description"]) == 500

    # Verify FK ondelete policies on the table definition.
    fks = {fk.parent.name: fk.ondelete for fk in PageTranslationJob.__table__.foreign_keys}
    assert fks == {"page_id": "CASCADE", "source_page_id": "SET NULL"}

    # Purging the source nulls source_page_id; purging the target deletes the job row.
    factory = bilingual_client._transport.app.state.sm.db.session_factory  # type: ignore[union-attr]
    assert (await bilingual_client.delete(f"{API}/{source['id']}")).status_code == 204
    assert (await bilingual_client.delete(f"{API}/{source['id']}/purge")).status_code == 204
    async with factory() as db:
        row = await db.get(PageTranslationJob, job_id)
        assert row is not None and row.source_page_id is None

    assert (await bilingual_client.delete(f"{API}/{sibling['id']}")).status_code == 204
    assert (await bilingual_client.delete(f"{API}/{sibling['id']}/purge")).status_code == 204
    async with factory() as db:
        assert await db.get(PageTranslationJob, job_id) is None
