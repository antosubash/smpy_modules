"""Bulk AI alt-text background task, API endpoints, and tenant isolation tests (#391)."""

from __future__ import annotations

import io

import pytest
from httpx import AsyncClient
from pagebuilder.media import ai_alt_text, ai_bulk, ai_bulk_jobs
from pagebuilder.models import MediaAsset
from PIL import Image
from simple_module_db import tenant_context
from sm_ai.contracts import AiCallError, AiCallResult

from tests.support.app import _client_fixture

pytestmark = pytest.mark.asyncio

API = "/api/pagebuilder"


def _make_png(width: int = 640, height: int = 480) -> bytes:
    img = Image.new("RGB", (width, height), color=(50, 160, 90))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def _upload(client: AsyncClient, name: str, folder: str | None = None) -> dict:
    data = {"folder": folder} if folder else {}
    resp = await client.post(
        f"{API}/uploads",
        files={"file": (name, _make_png(), "image/png")},
        data=data,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture(autouse=True)
def _reset_eager_jobs():
    ai_bulk_jobs.clear_eager_jobs()
    yield
    ai_bulk_jobs.clear_eager_jobs()


class TestBulkSuggestAltText:
    async def test_targets_only_empty_alt_text_and_never_auto_saves(
        self, authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = await _upload(authed_client, "empty-1.png", folder="hero")
        second = await _upload(authed_client, "filled.png", folder="hero")
        other = await _upload(authed_client, "other-folder.png", folder="docs")

        # Give `second` an existing alt text so bulk skips it.
        upd = await authed_client.put(
            f"{API}/uploads/{second['id']}", json={"alt_text": "Already described"}
        )
        assert upd.status_code == 200

        calls: list[dict[str, object]] = []

        async def fake_call(instruction, output_type, **kwargs):
            calls.append({"instruction": instruction, **kwargs})
            return AiCallResult(output="Green field illustration", model_name="vision-bulk")

        monkeypatch.setattr("sm_ai.contracts.call", fake_call)
        monkeypatch.setattr(ai_bulk_jobs, "celery_eager", lambda: True)

        resp = await authed_client.post(
            f"{API}/uploads/suggest-alt-text/bulk",
            json={"locale": "en", "folder": "hero"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers.get("cache-control") == "private, no-store"
        job = resp.json()
        assert job["status"] == "succeeded"
        assert job["total"] == 1
        assert job["processed"] == 1
        assert len(job["suggestions"]) == 1
        assert job["suggestions"][0]["asset_id"] == first["id"]
        assert job["suggestions"][0]["suggested_alt_text"] == "Green field illustration"
        assert job["suggestions"][0]["model_name"] == "vision-bulk"
        assert job["suggestions"][0]["error"] is None

        # Verify metering args passed to sm_ai.contracts.call.
        assert len(calls) == 1
        assert calls[0]["tier"] == "vision"
        assert calls[0]["source"] == "pagebuilder:media_alt_text_bulk"
        assert calls[0]["tenant_id"] == "default"
        assert str(calls[0]["idempotency_key"]).startswith("pb:media-alt:")
        assert str(calls[0]["idempotency_key"]).endswith(f":{first['id']}")

        # Poll endpoint returns the same job.
        polled = await authed_client.get(f"{API}/uploads/suggest-alt-text/bulk/{job['job_id']}")
        assert polled.status_code == 200
        assert polled.headers.get("cache-control") == "private, no-store"
        assert polled.json()["job_id"] == job["job_id"]

        # Critical invariant: MediaAsset.alt_text was NOT mutated.
        detail = await authed_client.get(f"{API}/uploads/{first['id']}")
        assert detail.json()["asset"]["alt_text"] == ""
        assert other["id"] != first["id"]

    async def test_stops_on_quota_exceeded_and_reports_error(
        self, authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await _upload(authed_client, "one.png")
        await _upload(authed_client, "two.png")

        attempts = 0

        async def fake_call(instruction, output_type, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return AiCallResult(output="First description", model_name="vision-bulk")
            raise AiCallError("quota_exceeded")

        monkeypatch.setattr("sm_ai.contracts.call", fake_call)
        monkeypatch.setattr(ai_bulk_jobs, "celery_eager", lambda: True)

        resp = await authed_client.post(f"{API}/uploads/suggest-alt-text/bulk", json={})
        assert resp.status_code == 200
        job = resp.json()
        assert job["error"] == "quota_exceeded"
        assert len(job["suggestions"]) == 2
        assert job["suggestions"][0]["suggested_alt_text"] == "First description"
        assert job["suggestions"][1]["error"] == "quota_exceeded"
        assert attempts == 2

    async def test_absent_sm_ai_returns_503(
        self, authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ai_alt_text, "is_ai_installed", lambda: False)
        resp = await authed_client.post(f"{API}/uploads/suggest-alt-text/bulk", json={})
        assert resp.status_code == 503
        assert resp.json()["detail"] == "ai_not_configured"

    async def test_bulk_runner_is_strictly_tenant_isolated(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        media_root = tmp_path / "media"
        png = _make_png(200, 200)

        async for client in _client_fixture(
            tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
        ):
            app = client._transport.app  # type: ignore[union-attr]
            factory = app.state.sm.db.session_factory

            for tid, fname in (("tenant-a", "a.png"), ("tenant-b", "b.png")):
                tdir = media_root / tid
                tdir.mkdir(parents=True, exist_ok=True)
                (tdir / fname).write_bytes(png)
                with tenant_context(tid):
                    async with factory() as db:
                        db.add(
                            MediaAsset(
                                filename=fname,
                                original_filename=fname,
                                content_type="image/png",
                                size_bytes=len(png),
                                variants={},
                            )
                        )
                        await db.commit()

            seen_tenants: list[str] = []

            async def fake_call(
                instruction, output_type, _seen=seen_tenants, **kwargs
            ):
                _seen.append(str(kwargs["tenant_id"]))
                return AiCallResult(output="Tenant image", model_name="vision-bulk")

            monkeypatch.setattr("sm_ai.contracts.call", fake_call)

            result = await ai_bulk.run_bulk_suggest_alt_text_async(
                factory,
                tenant_id="tenant-a",
                locale="en",
                run_id="run-iso-1",
                media_root=media_root,
            )
            assert result["total"] == 1
            assert [s["original_filename"] for s in result["suggestions"]] == ["a.png"]
            assert seen_tenants == ["tenant-a"]

            # Eager job cached under tenant-a must not be visible to tenant-b.
            ai_bulk_jobs._remember_eager_job(
                "tenant-a",
                ai_bulk_jobs.BulkAltTextJobRead(
                    job_id="job-a", status="succeeded", locale="en", total=1, processed=1
                ),
            )
            with tenant_context("tenant-b"):
                async with factory() as db:
                    job_b = await ai_bulk_jobs.get_bulk_job(
                        db, tenant_id="tenant-b", job_id="job-a"
                    )
                    assert job_b is None
