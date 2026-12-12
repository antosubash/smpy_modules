"""Tests for the Images notifications adopter (#573)."""

from __future__ import annotations

import builtins
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from background_tasks.core import sync_db
from simple_module_core.settings.settings_hydrate import env_supplied_fields
from simple_module_db import finalize_session
from sm_images.contracts import StepOutcome
from sm_images.core import notifications
from sm_images.core.notifications import (
    KIND_PROCESSING_FAILED,
    KIND_PROCESSING_FINISHED,
    LABEL_KEY_PROCESSING_FAILED,
    LABEL_KEY_PROCESSING_FINISHED,
    notify_import_terminal,
    register_notification_kinds,
)
from sm_images.core.tenancy import tenant_scope
from sm_images.ingest.imports import terminal as import_terminal
from sm_images.jobs.regroup import jobs as regroup_jobs
from sm_images.models import Collection, ImportJob, RegroupJob
from sm_images.models.enums import ImportKind, JobStatus
from sm_images.models.regroup_job import COMPLETED as REGROUP_COMPLETED
from sm_images.models.regroup_job import FAILED as REGROUP_FAILED
from sm_images.module import ImagesModule
from sm_notifications.contracts import all_kinds
from sm_notifications.core import settings as notif_settings
from sm_notifications.core import worker as notif_worker
from sm_notifications.core.tenancy import all_tenants as notif_all_tenants
from sm_notifications.models import Base as NotificationsBase
from sm_notifications.models import Notification
from sm_notifications.module import NotificationsModule
from sqlalchemy import select

from tests.support.pipeline import Scripted, use_steps

pytestmark = pytest.mark.notifications

LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_images" / "locales"
DEFAULT_STEPS = {"exif": {"enabled": True}, "renditions": {"enabled": True}}


@pytest_asyncio.fixture
async def notif_pipe(pipe, monkeypatch, captured_tasks):
    """Create notifications tables on ``pipe``'s DB and route ``notify_in_worker`` there."""
    async with pipe.db_state.engine.begin() as conn:
        await conn.run_sync(NotificationsBase.metadata.create_all)
    monkeypatch.setattr(
        notif_worker, "worker_session_factory", lambda: pipe.db_state.session_factory
    )
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=False, default_tenant_id="default"),
    )
    missing_env = Path("/nonexistent/.env")
    monkeypatch.setattr("simple_module_core.settings.dotenv.find_env_file", lambda: missing_env)
    monkeypatch.setattr(
        "simple_module_hosting.config.host_settings.find_env_file", lambda: missing_env
    )
    env_supplied_fields.cache_clear()
    notif_settings.reset()
    register_notification_kinds()
    yield pipe
    env_supplied_fields.cache_clear()
    notif_settings.reset()


async def _make_collection(
    pipe, *, owner_id: str, name: str, steps: dict | None = None
) -> Collection:
    async with pipe.db_state.session_factory() as db:
        row = Collection(
            slug=f"c-{uuid.uuid4().hex[:8]}",
            name=name,
            owner_id=owner_id,
            pipeline_config={"steps": steps if steps is not None else DEFAULT_STEPS},
        )
        db.add(row)
        await db.commit()
        return row


async def _all_notifs(pipe) -> list[Notification]:
    async with pipe.db_state.session_factory() as db:
        rows = (await db.execute(notif_all_tenants(select(Notification)))).scalars().all()
        return list(rows)


def test_kinds_registered_at_import_with_locale_keys_and_optional_dep():
    by_key = {k.key: k for k in all_kinds()}
    assert KIND_PROCESSING_FINISHED in by_key
    assert KIND_PROCESSING_FAILED in by_key
    assert by_key[KIND_PROCESSING_FINISHED].label_key == LABEL_KEY_PROCESSING_FINISHED
    assert by_key[KIND_PROCESSING_FAILED].label_key == LABEL_KEY_PROCESSING_FAILED
    assert NotificationsModule().meta.name in ImagesModule().meta.optional_depends_on

    for lang in ("en", "de"):
        data = json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        for key in (LABEL_KEY_PROCESSING_FINISHED, LABEL_KEY_PROCESSING_FAILED):
            _, section, leaf = key.split(".")
            assert isinstance(data[section][leaf], str) and data[section][leaf].strip()


async def test_collection_batch_notifies_once_when_last_image_finishes(notif_pipe):
    coll = await _make_collection(notif_pipe, owner_id="owner-1", name="Field Survey")
    img1 = await notif_pipe.image(coll)
    img2 = await notif_pipe.image(coll)
    img3 = await notif_pipe.image(coll)

    await notif_pipe.run(img1)
    await notif_pipe.run(img2)
    assert await _all_notifs(notif_pipe) == []

    await notif_pipe.run(img3)
    rows = await _all_notifs(notif_pipe)
    assert len(rows) == 1
    n = rows[0]
    assert n.user_id == "owner-1"
    assert n.kind == KIND_PROCESSING_FINISHED
    assert n.link == f"/admin/images/{coll.id}"
    assert n.dedupe_key == f"images:proc:{coll.id}:3"
    assert "Field Survey" in n.title
    assert "3 images" in (n.body or "")


async def test_collection_processing_failed_notifies_owner(notif_pipe):
    fail_step = Scripted("acme.fail")
    fail_step.outcome = StepOutcome.failed("boom", "bad image")
    use_steps(fail_step)
    coll = await _make_collection(
        notif_pipe, owner_id="owner-2", name="Broken Batch", steps={"acme.fail": {"enabled": True}}
    )
    img = await notif_pipe.image(coll)

    await notif_pipe.run(img)
    rows = await _all_notifs(notif_pipe)
    assert len(rows) == 1
    assert rows[0].kind == KIND_PROCESSING_FAILED
    assert rows[0].user_id == "owner-2"
    assert rows[0].link == f"/admin/images/{coll.id}"
    assert "1 image of 1 failed" in (rows[0].body or "")


async def test_missing_owner_skips_notification(notif_pipe):
    coll = await _make_collection(notif_pipe, owner_id="   ", name="Orphan")
    img = await notif_pipe.image(coll)

    await notif_pipe.run(img)
    assert await _all_notifs(notif_pipe) == []


async def test_import_job_terminal_notifications_and_dedupe(notif_pipe):
    coll = await _make_collection(notif_pipe, owner_id="owner-imp", name="Geo Import")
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
    # Re-sending the same terminal notification is deduplicated by dedupe_key.
    await notify_import_terminal(notif_pipe.runtime, "default", ok_id, 1, completed=True)

    rows = await _all_notifs(notif_pipe)
    assert len(rows) == 2
    by_kind = {r.kind: r for r in rows}
    assert by_kind[KIND_PROCESSING_FINISHED].user_id == "starter-1"
    assert by_kind[KIND_PROCESSING_FINISHED].link == f"/admin/images/{coll.id}"
    assert by_kind[KIND_PROCESSING_FAILED].user_id == "owner-imp"
    assert "bad_feed" in (by_kind[KIND_PROCESSING_FAILED].body or "")


async def test_regroup_job_completed_and_failed_notifications(notif_pipe):
    coll = await _make_collection(notif_pipe, owner_id="owner-rg", name="Regrouped")
    async with notif_pipe.db_state.session_factory() as db:
        j1 = RegroupJob(
            collection_id=coll.id, pattern="(?P<key>.+)", run_as="rg-user", scanned=5, assigned=4
        )
        db.add(j1)
        await finalize_session(db)
        j1_id = j1.id
    assert await regroup_jobs.finish(
        notif_pipe.runtime, "default", j1_id, 0, status=REGROUP_COMPLETED
    )

    async with notif_pipe.db_state.session_factory() as db:
        j2 = RegroupJob(collection_id=coll.id, pattern="(?P<key>.+)", run_as="rg-user")
        db.add(j2)
        await finalize_session(db)
        j2_id = j2.id
    assert await regroup_jobs.finish(
        notif_pipe.runtime, "default", j2_id, 0, status=REGROUP_FAILED, error_code="collection_gone"
    )

    rows = await _all_notifs(notif_pipe)
    assert len(rows) == 2
    assert {r.kind for r in rows} == {KIND_PROCESSING_FINISHED, KIND_PROCESSING_FAILED}
    assert all(r.link == f"/admin/images/{coll.id}" for r in rows)


@pytest.mark.unbound_tenant
async def test_tenant_isolation(notif_pipe, monkeypatch):
    monkeypatch.setattr(
        sync_db,
        "worker_tenancy",
        lambda: SimpleNamespace(multi_tenant=True, default_tenant="default"),
    )
    with tenant_scope("acme"):
        c_acme = await _make_collection(notif_pipe, owner_id="shared-user", name="Acme Set")
        i_acme = await notif_pipe.image(c_acme)
        await notif_pipe.run(i_acme, tenant="acme")
    with tenant_scope("beta"):
        c_beta = await _make_collection(notif_pipe, owner_id="shared-user", name="Beta Set")
        i_beta = await notif_pipe.image(c_beta)
        await notif_pipe.run(i_beta, tenant="beta")

    rows = await _all_notifs(notif_pipe)
    assert len(rows) == 2
    by_tenant = {r.tenant_id: r for r in rows}
    assert by_tenant["acme"].link == f"/admin/images/{c_acme.id}"
    assert by_tenant["beta"].link == f"/admin/images/{c_beta.id}"


async def test_absent_or_failing_notifications_never_breaks_processing(notif_pipe, monkeypatch):
    coll = await _make_collection(notif_pipe, owner_id="owner-safe", name="Safe")
    img1 = await notif_pipe.image(coll)

    async def _boom(**_kw):
        raise RuntimeError("notifications db unavailable")

    monkeypatch.setattr(notifications, "_notify_in_worker", _boom)
    await notif_pipe.run(img1)
    assert await _all_notifs(notif_pipe) == []

    # Also verify graceful no-op on ImportError when sm_notifications is absent.
    real_import = builtins.__import__

    def _missing(name, *args, **kwargs):
        if name.startswith("sm_notifications"):
            raise ImportError("no sm_notifications")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _missing)
    monkeypatch.delitem(sys.modules, "sm_notifications.contracts", raising=False)
    register_notification_kinds()
    await notifications.send_safe(
        tenant_id="default",
        recipient="owner-safe",
        kind=KIND_PROCESSING_FINISHED,
        title="t",
        body="b",
        link=f"/admin/images/{uuid.uuid4()}",
        dedupe_key="absent-check",
    )
