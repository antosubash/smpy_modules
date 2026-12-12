"""Tests for workflow notification kinds, failure alerts, and graceful degradation."""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest_asyncio
from background_tasks.core import sync_db
from pydantic import BaseModel
from sm_notifications.contracts import get_kind
from sm_notifications.core import worker as notif_worker
from sm_notifications.models import Base as NotifBase
from sm_workflows.api.control import retry
from sm_workflows.api.start import start_workflow
from sm_workflows.contracts import Run, workflow
from sm_workflows.core import constants as c
from sm_workflows.core.notifications import (
    _dedupe_key,
    notify_run_failed,
    register_notification_kinds,
)
from sm_workflows.core.status import RunStatus
from sm_workflows.engine import AdvanceOutcome, advance_run
from sm_workflows.engine.sweep import sweep

from tests.engine.support import insert_run

LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_workflows" / "locales"


class _Empty(BaseModel):
    pass


@pytest_asyncio.fixture
async def notif_sf(db_state, monkeypatch):
    """Add notifications tables to ``db_state`` and wire the notifications worker DB."""
    async with db_state.engine.begin() as conn:
        await conn.run_sync(NotifBase.metadata.create_all)
    monkeypatch.setattr(notif_worker, "worker_session_factory", lambda: db_state.session_factory)
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=False, default_tenant_id="default"),
    )
    return db_state.session_factory


def test_kinds_registered_with_real_locale_keys():
    assert register_notification_kinds() is True
    for key, label_key in (
        (c.NOTIF_KIND_APPROVAL_REQUESTED, c.NOTIF_LABEL_KEY_APPROVAL_REQUESTED),
        (c.NOTIF_KIND_RUN_FAILED, c.NOTIF_LABEL_KEY_RUN_FAILED),
    ):
        spec = get_kind(key)
        assert spec.label_key == label_key
        assert spec.label
        section, leaf = label_key.removeprefix(f"{c.LOCALE_NAMESPACE}.").split(".")
        for lang in ("en", "de"):
            catalog = json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))
            assert catalog[section][leaf].strip()


async def test_run_failed_notifies_initiator_and_retry_notifies_again(
    notif_sf, captured_notifications
):
    @workflow("t.boom", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, str]:
        del data
        await run.step("explode", lambda: (_ for _ in ()).throw(ValueError("bad input")), retries=1)
        return {}

    async with notif_sf() as db:
        s_user = await start_workflow(db, "t.boom", {}, initiator_user_id="starter-1")
        s_sys = await start_workflow(db, "t.boom", {}, initiator_user_id=None)
        await db.commit()

    assert await advance_run(notif_sf, s_user.run_id) is AdvanceOutcome.FAILED
    assert await advance_run(notif_sf, s_sys.run_id) is AdvanceOutcome.FAILED

    notes = captured_notifications.for_user("starter-1")
    assert len(notes) == 1
    assert notes[0].kind == c.NOTIF_KIND_RUN_FAILED
    assert notes[0].link == f"{c.ADMIN_VIEW_PREFIX}/{s_user.run_id}"
    assert "explode" in (notes[0].body or "")
    assert "bad input" in (notes[0].body or "")

    # Retrying and failing again bumps the fence, so the initiator is notified again.
    async with notif_sf() as db:
        assert await retry(db, s_user.run_id) is True
        await db.commit()
    assert await advance_run(notif_sf, s_user.run_id) is AdvanceOutcome.FAILED
    assert len(captured_notifications.for_user("starter-1")) == 2


async def test_sweep_stuck_failure_notifies_initiator(notif_sf, clock, captured_notifications):
    clock.freeze()
    run_id = await insert_run(
        notif_sf,
        "t.stuck",
        status=RunStatus.RUNNING.value,
        attempts=5,
        heartbeat_at=clock.now - timedelta(minutes=20),
        initiator_user_id="starter-2",
    )
    summary = await sweep(notif_sf, now=clock.now)
    assert summary.stuck_failed == 1
    notes = captured_notifications.for_user("starter-2")
    assert len(notes) == 1
    assert notes[0].kind == c.NOTIF_KIND_RUN_FAILED
    assert notes[0].link == f"{c.ADMIN_VIEW_PREFIX}/{run_id}"
    assert "no progress" in (notes[0].body or "")


async def test_graceful_noop_when_notifications_missing_or_broken(sf, monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "sm_notifications.contracts", None)
    assert register_notification_kinds() is False
    assert (
        await notify_run_failed(
            tenant_id="default",
            run_id="r1",
            run_name="t.wf",
            fence=1,
            initiator_user_id="u1",
            error={"code": "step_failed", "message": "boom"},
        )
        is False
    )

    monkeypatch.undo()

    async def _boom(**_kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _boom)
    with caplog.at_level("WARNING", logger="sm_workflows.core.notifications"):
        ok = await notify_run_failed(
            tenant_id="default",
            run_id="r1",
            run_name="t.wf",
            fence=1,
            initiator_user_id="u1",
            error={"code": "step_failed", "message": "boom"},
        )
    assert ok is False
    assert "RuntimeError" in caplog.text


def test_dedupe_key_caps_long_names():
    k1 = _dedupe_key("workflows:approval", "a" * 32, "w" * 120, "1")
    k2 = _dedupe_key("workflows:approval", "a" * 32, "w" * 120, "2")
    assert len(k1) <= 128
    assert len(k2) <= 128
    assert k1 != k2
