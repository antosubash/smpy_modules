"""Concurrency, CAS atomicity, and unfinished-claim tests for bulk alt-text jobs (#391)."""

from __future__ import annotations

import asyncio
import io

import pytest
from pagebuilder.media import ai_bulk, ai_bulk_store
from pagebuilder.models import MediaAltTextJob, MediaAsset
from PIL import Image
from simple_module_db import no_tenant, tenant_context
from sm_ai.contracts import AiCallResult

from tests.support.app import _client_fixture

pytestmark = pytest.mark.asyncio


def _make_png(width: int = 120, height: int = 120) -> bytes:
    img = Image.new("RGB", (width, height), color=(90, 90, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestBulkCasAtomicity:
    async def test_overlapping_delivery_does_not_duplicate_calls_or_prematurely_succeed(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """While worker 1 is mid-call on asset 1/2, an overlapping delivery must exit cleanly."""
        media_root = tmp_path / "media"
        png = _make_png()

        async for client in _client_fixture(
            tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
        ):
            app = client._transport.app  # type: ignore[union-attr]
            factory = app.state.sm.db.session_factory
            tdir = media_root / "default"
            tdir.mkdir(parents=True, exist_ok=True)
            for name in ("first.png", "second.png"):
                (tdir / name).write_bytes(png)
            with tenant_context("default"):
                async with factory() as db:
                    for name in ("first.png", "second.png"):
                        db.add(
                            MediaAsset(
                                filename=name,
                                original_filename=name,
                                content_type="image/png",
                                size_bytes=len(png),
                                variants={},
                            )
                        )
                    await db.commit()

            first_entered = asyncio.Event()
            release_first = asyncio.Event()
            call_count = 0

            async def gated_call(
                instruction,
                output_type,
                *,
                _first=first_entered,
                _release=release_first,
                **kwargs,
            ):
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    _first.set()
                    await _release.wait()
                return AiCallResult(output=f"Alt {call_count}", model_name="vision-cas")

            monkeypatch.setattr("sm_ai.contracts.call", gated_call)

            async def run_worker(_factory=factory) -> dict:
                with no_tenant():
                    return await ai_bulk.run_bulk_suggest_alt_text_async(
                        _factory,
                        tenant_id="default",
                        locale="en",
                        run_id="overlap-job-1",
                        media_root=media_root,
                    )

            worker1 = asyncio.create_task(run_worker())
            await first_entered.wait()

            # Overlapping worker 2 arrives while worker 1 is still on asset 1/2.
            worker2_result = await run_worker()
            assert worker2_result["processed"] == 0

            # Job must STILL be running (not prematurely marked succeeded at 0/2 or 1/2).
            with tenant_context("default"):
                async with factory() as db:
                    mid = await db.get(MediaAltTextJob, "overlap-job-1")
                    assert mid is not None
                    assert mid.status == "running"

            release_first.set()
            worker1_result = await worker1
            assert call_count == 2
            assert worker1_result["processed"] == 2
            assert len(worker1_result["suggestions"]) == 2

            with tenant_context("default"):
                async with factory() as db:
                    final = await db.get(MediaAltTextJob, "overlap-job-1")
                    assert final is not None
                    assert final.status == "succeeded"
                    assert final.processed == 2

    async def test_concurrent_claim_asset_on_sqlite_allows_only_one_winner(
        self, tmp_path
    ) -> None:
        async for client in _client_fixture(
            tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
        ):
            app = client._transport.app  # type: ignore[union-attr]
            factory = app.state.sm.db.session_factory
            with tenant_context("default"):
                acquired, _ = await ai_bulk_store.acquire_job_lease(
                    factory,
                    run_id="cas-claim-1",
                    tenant_id="default",
                    locale="en",
                    folder=None,
                    total=1,
                    lease_owner="owner-1",
                )
                assert acquired is True
                results = await asyncio.gather(
                    ai_bulk_store.claim_asset(
                        factory,
                        run_id="cas-claim-1",
                        tenant_id="default",
                        lease_owner="owner-1",
                        asset_id=42,
                    ),
                    ai_bulk_store.claim_asset(
                        factory,
                        run_id="cas-claim-1",
                        tenant_id="default",
                        lease_owner="owner-1",
                        asset_id=42,
                    ),
                )
                assert sorted(results) == [False, True]

    async def test_finish_job_never_succeeds_with_unfinished_claims(self, tmp_path) -> None:
        async for client in _client_fixture(
            tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
        ):
            app = client._transport.app  # type: ignore[union-attr]
            factory = app.state.sm.db.session_factory
            with tenant_context("default"):
                await ai_bulk_store.acquire_job_lease(
                    factory,
                    run_id="unfinished-1",
                    tenant_id="default",
                    locale="en",
                    folder=None,
                    total=1,
                    lease_owner="owner-u",
                )
                claimed = await ai_bulk_store.claim_asset(
                    factory,
                    run_id="unfinished-1",
                    tenant_id="default",
                    lease_owner="owner-u",
                    asset_id=99,
                )
                assert claimed is True

                # Finish without recording suggestion for asset 99 -> must NOT be 'succeeded'.
                await ai_bulk_store.finish_job(
                    factory,
                    run_id="unfinished-1",
                    tenant_id="default",
                    lease_owner="owner-u",
                    top_error=None,
                )
                async with factory() as db:
                    job = await db.get(MediaAltTextJob, "unfinished-1")
                    assert job is not None
                    assert job.status == "failed"
                    assert job.error == "ai_error"
