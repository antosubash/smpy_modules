"""Job, localization, availability, and boundary tests for Images notifications (#573)."""

from __future__ import annotations

import builtins
import logging
import sys
import uuid
from types import SimpleNamespace

import pytest
from simple_module_db import finalize_session
from sm_images.core.notifications import (
    KIND_PROCESSING_FAILED,
    KIND_PROCESSING_FINISHED,
    configure_app,
    notifications_available,
    notify_import_terminal,
    register_notification_kinds,
    send_safe,
)
from sm_images.core.notifications import runtime as notif_runtime
from sm_images.ingest.imports import access as import_access
from sm_images.ingest.imports import cleanup as import_cleanup
from sm_images.ingest.imports import terminal as import_terminal
from sm_images.ingest.imports import zip_upload
from sm_images.jobs.regroup import jobs as regroup_jobs
from sm_images.models import ImportJob, RegroupJob
from sm_images.models.enums import ImportKind, JobStatus
from sm_images.models.regroup_job import COMPLETED as REGROUP_COMPLETED
from sm_images.models.regroup_job import FAILED as REGROUP_FAILED
from sqlalchemy import update

from tests.core.conftest import all_notifs, make_collection

pytestmark = pytest.mark.notifications


async def test_import_terminal_dedupe_and_stale_generation_fence(notif_pipe):
    coll = await make_collection(notif_pipe, owner_id="owner-imp", name="Geo Import")
    async with notif_pipe.db_state.session_factory() as db:
        ok_job = ImportJob(
            collection_id=coll.id,
            kind=ImportKind.GEOJSON_URL,
            status=JobStatus.RUNNING,
            generation=1,
            run_as="starter-1",
            total_count=2,
            checkpoint_index=2,
            done_count=2,
        )
        err_job = ImportJob(
            collection_id=coll.id,
            kind=ImportKind.GEOJSON_URL,
            status=JobStatus.RUNNING,
            generation=1,
            run_as=None,
            total_count=1,
            checkpoint_index=0,
        )
        cancel_job = ImportJob(
            collection_id=coll.id,
            kind=ImportKind.GEOJSON_URL,
            status=JobStatus.RUNNING,
            generation=1,
            run_as="starter-1",
        )
        db.add_all([ok_job, err_job, cancel_job])
        await finalize_session(db)
        ok_id, err_id, cancel_id = ok_job.id, err_job.id, cancel_job.id

    assert await import_terminal.try_complete(notif_pipe.runtime, "default", ok_id, 1)
    assert await import_terminal.fail(notif_pipe.runtime, "default", err_id, 1, "bad_feed")
    assert await import_terminal.finish(
        notif_pipe.runtime, "default", cancel_id, 1, JobStatus.CANCELLED
    )
    # Re-sending the same terminal notification is deduplicated.
    await notify_import_terminal(notif_pipe.runtime, "default", ok_id, 1, completed=True)

    # Simulate a restart bumping generation and changing actor before a stale notify fires.
    async with notif_pipe.db_state.session_factory() as db:
        await db.execute(
            update(ImportJob)
            .where(ImportJob.id == ok_id)
            .values(generation=2, status=JobStatus.RUNNING, run_as="new-actor")
        )
        await finalize_session(db)
    await notify_import_terminal(notif_pipe.runtime, "default", ok_id, 1, completed=True)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 2
    assert all(r.user_id != "new-actor" for r in rows)
    by_kind = {r.kind: r for r in rows}
    assert by_kind[KIND_PROCESSING_FINISHED].user_id == "starter-1"
    assert by_kind[KIND_PROCESSING_FAILED].user_id == "owner-imp"
    assert "bad_feed" in (by_kind[KIND_PROCESSING_FAILED].body or "")


async def test_zip_upload_failure_notifies_once(notif_pipe):
    coll = await make_collection(notif_pipe, owner_id="owner-zip", name="Zip Set")
    async with notif_pipe.db_state.session_factory() as db:
        job = ImportJob(
            collection_id=coll.id,
            kind=ImportKind.ZIP,
            status=JobStatus.UPLOADING,
            generation=1,
            run_as="zip-user",
        )
        db.add(job)
        await finalize_session(db)
        row_snap = job

    await zip_upload.fail_upload(notif_pipe.runtime, "default", row_snap, "upload_expired")
    await zip_upload.fail_upload(notif_pipe.runtime, "default", row_snap, "upload_expired")

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 1
    assert rows[0].kind == KIND_PROCESSING_FAILED
    assert rows[0].user_id == "zip-user"
    assert "upload_expired" in (rows[0].body or "")


async def test_regroup_completed_preview_and_failed_notifications(notif_pipe):
    coll = await make_collection(notif_pipe, owner_id="owner-rg", name="Regrouped")
    async with notif_pipe.db_state.session_factory() as db:
        j1 = RegroupJob(
            collection_id=coll.id,
            pattern="(?P<key>.+)",
            run_as="rg-user",
            scanned=5,
            assigned=4,
            dry_run=False,
        )
        db.add(j1)
        await finalize_session(db)
        j1_id = j1.id
    assert await regroup_jobs.finish(
        notif_pipe.runtime, "default", j1_id, 0, status=REGROUP_COMPLETED
    )

    async with notif_pipe.db_state.session_factory() as db:
        j_prev = RegroupJob(
            collection_id=coll.id,
            pattern="(?P<key>.+)",
            run_as="rg-user",
            scanned=5,
            assigned=3,
            dry_run=True,
        )
        db.add(j_prev)
        await finalize_session(db)
        j_prev_id = j_prev.id
    assert await regroup_jobs.finish(
        notif_pipe.runtime, "default", j_prev_id, 0, status=REGROUP_COMPLETED
    )

    async with notif_pipe.db_state.session_factory() as db:
        j2 = RegroupJob(collection_id=coll.id, pattern="(?P<key>.+)", run_as="rg-user")
        db.add(j2)
        await finalize_session(db)
        j2_id = j2.id
    assert await regroup_jobs.finish(
        notif_pipe.runtime, "default", j2_id, 0, status=REGROUP_FAILED, error_code="collection_gone"
    )

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 3
    preview = [r for r in rows if "preview" in r.title.lower()]
    assert len(preview) == 1
    assert "would assign 3" in (preview[0].body or "")
    assert any(r.kind == KIND_PROCESSING_FAILED for r in rows)


async def test_german_localization_delivery(notif_pipe, monkeypatch):
    monkeypatch.setenv("SM_I18N_DEFAULT_LOCALE", "de")
    coll = await make_collection(notif_pipe, owner_id="owner-de", name="Feldstudie")
    img = await notif_pipe.image(coll)
    await notif_pipe.run(img)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 1
    assert rows[0].title == "Bildverarbeitung für Feldstudie abgeschlossen"
    assert rows[0].body == "1 Bild wurde verarbeitet."


async def test_unmounted_notifications_skips_db_work(notif_pipe):
    class _FakeApp:
        state = SimpleNamespace(sm=SimpleNamespace(modules=[]))

    app = _FakeApp()
    configure_app(app)
    try:
        assert notifications_available() is False
        coll = await make_collection(notif_pipe, owner_id="owner-off", name="Disabled")
        await notif_pipe.run(await notif_pipe.image(coll))
        assert await all_notifs(notif_pipe) == []
    finally:
        configure_app(None)


async def test_runtime_failure_and_missing_package_are_safe(notif_pipe, monkeypatch, caplog):
    coll = await make_collection(notif_pipe, owner_id="owner-safe", name="Safe")
    img = await notif_pipe.image(coll)

    with monkeypatch.context() as mp:

        async def _boom(**_kw):
            raise RuntimeError("notifications db unavailable")

        mp.setattr(notif_runtime, "_notify_in_worker", _boom)
        await notif_pipe.run(img)
    assert await all_notifs(notif_pipe) == []

    real_import = builtins.__import__

    def _missing(name, *args, **kwargs):
        if name.startswith("sm_notifications"):
            raise ImportError("no sm_notifications")
        return real_import(name, *args, **kwargs)

    caplog.clear()
    with caplog.at_level(logging.WARNING), monkeypatch.context() as mp:
        mp.setattr(builtins, "__import__", _missing)
        mp.delitem(sys.modules, "sm_notifications.contracts", raising=False)
        assert notifications_available() is False
        register_notification_kinds()
        await send_safe(
            tenant_id="default",
            recipient="owner-safe",
            kind=KIND_PROCESSING_FINISHED,
            title="t",
            body="b",
            link=f"/admin/images/{uuid.uuid4()}",
            dedupe_key="absent-check",
        )
    assert "send_failed" not in caplog.text


@pytest.mark.parametrize(
    ("title_len", "body_len", "dedupe_len"),
    [(199, 1999, 127), (200, 2000, 128), (201, 2001, 129)],
)
async def test_send_safe_clamps_limits_and_strips_nul(monkeypatch, title_len, body_len, dedupe_len):
    captured: dict[str, str] = {}

    async def _capture(**kw):
        captured["title"] = kw["title"]
        captured["body"] = kw["body"]
        captured["dedupe_key"] = kw["dedupe_key"]
        return []

    monkeypatch.setattr(notif_runtime, "_notify_in_worker", _capture)
    await send_safe(
        tenant_id="default",
        recipient="u1",
        kind=KIND_PROCESSING_FINISHED,
        title="t" * title_len + "\x00",
        body="b" * body_len + "\x00",
        link="/admin/images/1",
        dedupe_key="k" * dedupe_len + "\x00",
    )
    assert len(captured["title"]) == min(title_len, 200) and "\x00" not in captured["title"]
    assert len(captured["body"]) == min(body_len, 2000) and "\x00" not in captured["body"]
    assert (
        len(captured["dedupe_key"]) == min(dedupe_len, 128) and "\x00" not in captured["dedupe_key"]
    )


@pytest.mark.parametrize("mode", ["revoke", "delete"])
async def test_import_cancel_paths_reevaluate_collection_settlement(notif_pipe, mode):
    coll = await make_collection(notif_pipe, owner_id="owner-can", name="Cancel Path")
    async with notif_pipe.db_state.session_factory() as db:
        job = ImportJob(
            collection_id=coll.id,
            kind=ImportKind.GEOJSON_URL,
            status=JobStatus.RUNNING,
            generation=1,
            run_as="actor-can",
        )
        db.add(job)
        await finalize_session(db)
        job_id = job.id
    await notif_pipe.run(await notif_pipe.image(coll))
    assert await all_notifs(notif_pipe) == []

    if mode == "revoke":
        assert await import_access.revoke(notif_pipe.runtime, "default", job_id, 1)
    else:
        await import_cleanup.delete_job(notif_pipe.runtime, "default", job_id)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 1
    assert rows[0].kind == KIND_PROCESSING_FINISHED
    assert rows[0].user_id == "owner-can"
