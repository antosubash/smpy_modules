"""Core tests for the Images notifications adopter (#573)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from background_tasks.core import sync_db
from simple_module_db import finalize_session
from sm_images.contracts import StepOutcome
from sm_images.core.notifications import (
    KIND_PROCESSING_FAILED,
    KIND_PROCESSING_FINISHED,
    LABEL_KEY_PROCESSING_FAILED,
    LABEL_KEY_PROCESSING_FINISHED,
    notify_collection_processed,
)
from sm_images.core.notifications import hooks as notif_hooks
from sm_images.core.tenancy import tenant_scope
from sm_images.ingest.imports import terminal as import_terminal
from sm_images.models import Collection, Image, ImportJob, Prompt, StepRun
from sm_images.models.enums import ImportKind, JobStatus, PromptScope, StepStatus
from sm_images.module import ImagesModule
from sm_notifications.contracts import all_kinds
from sm_notifications.module import NotificationsModule
from sqlalchemy import delete, select, update

from tests.core.conftest import all_notifs, make_collection
from tests.support.pipeline import Scripted, use_steps

pytestmark = pytest.mark.notifications

LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_images" / "locales"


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
    coll = await make_collection(notif_pipe, owner_id="owner-1", name="Field Survey")
    img1 = await notif_pipe.image(coll)
    img2 = await notif_pipe.image(coll)
    img3 = await notif_pipe.image(coll)

    await notif_pipe.run(img1)
    await notif_pipe.run(img2)
    assert await all_notifs(notif_pipe) == []

    await notif_pipe.run(img3)
    rows = await all_notifs(notif_pipe)
    assert len(rows) == 1
    n = rows[0]
    assert n.user_id == "owner-1"
    assert n.kind == KIND_PROCESSING_FINISHED
    assert n.link == f"/admin/images/{coll.id}"
    assert n.dedupe_key is not None and n.dedupe_key.startswith(f"images:proc:{coll.id}:")
    assert "Field Survey" in n.title
    assert "3 images" in (n.body or "")


async def test_collection_delete_and_replace_does_not_collide_dedupe_key(notif_pipe):
    ok_step = Scripted("acme.ok")
    fail_step = Scripted("acme.fail")
    fail_step.outcome = StepOutcome.failed("boom", "bad")
    use_steps(ok_step, fail_step)
    coll = await make_collection(
        notif_pipe, owner_id="owner-rep", name="Replace Set", steps={"acme.ok": {"enabled": True}}
    )
    img1 = await notif_pipe.image(coll)
    img2 = await notif_pipe.image(coll)
    await notif_pipe.run(img1)
    await notif_pipe.run(img2)
    assert len(await all_notifs(notif_pipe)) == 1

    async with notif_pipe.db_state.session_factory() as db:
        await db.execute(update(Image).where(Image.id == img1).values(is_deleted=True))
        await db.execute(
            update(Collection)
            .where(Collection.id == coll.id)
            .values(pipeline_config={"steps": {"acme.fail": {"enabled": True}}})
        )
        await finalize_session(db)
    img3 = await notif_pipe.image(coll)
    await notif_pipe.run(img3)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 2
    assert {r.kind for r in rows} == {KIND_PROCESSING_FINISHED, KIND_PROCESSING_FAILED}


async def test_empty_pipeline_delete_and_replace_produces_two_notifications(notif_pipe):
    coll = await make_collection(notif_pipe, owner_id="owner-empty", name="Empty Pipe", steps={})
    img1 = await notif_pipe.image(coll)
    await notif_pipe.run(img1)
    assert len(await all_notifs(notif_pipe)) == 1

    async with notif_pipe.db_state.session_factory() as db:
        await db.execute(update(Image).where(Image.id == img1).values(is_deleted=True))
        await finalize_session(db)
    img2 = await notif_pipe.image(coll)
    await notif_pipe.run(img2)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 2
    assert all(r.kind == KIND_PROCESSING_FINISHED for r in rows)

    # Hard-purging the already-trashed image does not change the live fingerprint.
    async with notif_pipe.db_state.session_factory() as db:
        await db.execute(
            delete(Image).where(Image.id == img1).execution_options(include_deleted=True)
        )
        await finalize_session(db)
    await notify_collection_processed(notif_pipe.runtime, "default", coll.id)
    assert len(await all_notifs(notif_pipe)) == 2


async def test_disabled_historical_step_failure_does_not_mark_reprocess_failed(notif_pipe):
    ok_step = Scripted("acme.ok")
    fail_step = Scripted("acme.fail")
    fail_step.outcome = StepOutcome.failed("boom", "bad")
    use_steps(ok_step, fail_step)
    coll = await make_collection(
        notif_pipe,
        owner_id="owner-hist",
        name="Disabled Step",
        steps={"acme.fail": {"enabled": True}},
    )
    img = await notif_pipe.image(coll)
    await notif_pipe.run(img)
    first = await all_notifs(notif_pipe)
    assert len(first) == 1 and first[0].kind == KIND_PROCESSING_FAILED

    async with notif_pipe.db_state.session_factory() as db:
        await db.execute(
            update(Collection)
            .where(Collection.id == coll.id)
            .values(
                pipeline_config={
                    "steps": {"acme.fail": {"enabled": False}, "acme.ok": {"enabled": True}}
                }
            )
        )
        await db.execute(
            update(Image)
            .where(Image.id == img)
            .values(processing_generation=Image.processing_generation + 1)
        )
        await finalize_session(db)
    await notif_pipe.run(img)
    rows = await all_notifs(notif_pipe)
    assert len(rows) == 2
    assert any(r.kind == KIND_PROCESSING_FINISHED for r in rows)


async def test_active_import_reevaluates_processing_failure_on_completion(notif_pipe):
    fail_step = Scripted("acme.fail")
    fail_step.outcome = StepOutcome.failed("boom", "bad")
    use_steps(fail_step)
    coll = await make_collection(
        notif_pipe, owner_id="owner-act", name="Active Imp", steps={"acme.fail": {"enabled": True}}
    )
    async with notif_pipe.db_state.session_factory() as db:
        job = ImportJob(
            collection_id=coll.id,
            kind=ImportKind.GEOJSON_URL,
            status=JobStatus.RUNNING,
            generation=1,
            run_as="starter-act",
            total_count=1,
            checkpoint_index=1,
            done_count=1,
        )
        db.add(job)
        await finalize_session(db)
        job_id = job.id
    img = await notif_pipe.image(coll)
    await notif_pipe.run(img)
    assert await all_notifs(notif_pipe) == []

    assert await import_terminal.try_complete(notif_pipe.runtime, "default", job_id, 1)
    rows = await all_notifs(notif_pipe)
    assert len(rows) == 2
    assert {r.kind for r in rows} == {KIND_PROCESSING_FINISHED, KIND_PROCESSING_FAILED}


async def test_disabled_prompt_failure_does_not_mark_collection_failed(notif_pipe):
    ok_step = Scripted("acme.ok")
    use_steps(ok_step)
    coll = await make_collection(
        notif_pipe, owner_id="owner-pr", name="Prompt Set", steps={"acme.ok": {"enabled": True}}
    )
    img = await notif_pipe.image(coll)
    async with notif_pipe.db_state.session_factory() as db:
        db.add(StepRun(image_id=img, step="prompt:old-disabled", status=StepStatus.FAILED))
        await finalize_session(db)
    await notif_pipe.run(img)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 1
    assert rows[0].kind == KIND_PROCESSING_FINISHED


async def test_auto_run_prompt_failure_marks_collection_failed(notif_pipe):
    ok_step = Scripted("acme.ok")
    use_steps(ok_step)
    coll = await make_collection(
        notif_pipe, owner_id="owner-ar", name="AutoRun Set", steps={"acme.ok": {"enabled": True}}
    )
    img = await notif_pipe.image(coll)
    async with notif_pipe.db_state.session_factory() as db:
        prompt = Prompt(
            collection_id=coll.id,
            name="Auto Check",
            scope=PromptScope.IMAGE,
            instruction="Check image",
            auto_run=True,
        )
        db.add(prompt)
        await db.flush()
        db.add(StepRun(image_id=img, step=f"prompt:{prompt.id}", status=StepStatus.FAILED))
        await finalize_session(db)
    await notif_pipe.run(img)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 1
    assert rows[0].kind == KIND_PROCESSING_FAILED


async def test_lookup_db_error_never_rolls_back_image_processing(notif_pipe, monkeypatch):
    coll = await make_collection(notif_pipe, owner_id="owner-err", name="Isolated")
    img = await notif_pipe.image(coll)

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("db lookup boom")

    monkeypatch.setattr(notif_hooks, "collect_batch_state", _boom)
    await notif_pipe.run(img)

    async with notif_pipe.db_state.session_factory() as db:
        refreshed = (await db.execute(select(Image).where(Image.id == img))).scalar_one()
        assert refreshed.processed_generation == refreshed.processing_generation
    assert await all_notifs(notif_pipe) == []


async def test_missing_owner_skips_notification(notif_pipe):
    coll = await make_collection(notif_pipe, owner_id="   ", name="Orphan")
    img = await notif_pipe.image(coll)
    await notif_pipe.run(img)
    assert await all_notifs(notif_pipe) == []


@pytest.mark.unbound_tenant
async def test_tenant_isolation(notif_pipe, monkeypatch):
    monkeypatch.setattr(
        sync_db,
        "worker_tenancy",
        lambda: SimpleNamespace(multi_tenant=True, default_tenant="default"),
    )
    with tenant_scope("acme"):
        c_acme = await make_collection(notif_pipe, owner_id="shared-user", name="Acme Set")
        await notif_pipe.run(await notif_pipe.image(c_acme), tenant="acme")
    with tenant_scope("beta"):
        c_beta = await make_collection(notif_pipe, owner_id="shared-user", name="Beta Set")
        await notif_pipe.run(await notif_pipe.image(c_beta), tenant="beta")

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 2
    by_tenant = {r.tenant_id: r for r in rows}
    assert by_tenant["acme"].link == f"/admin/images/{c_acme.id}"
    assert by_tenant["beta"].link == f"/admin/images/{c_beta.id}"
