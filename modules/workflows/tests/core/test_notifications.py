"""Tests for workflow notification kinds, failure alerts, limits, and degradation."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from sm_notifications.contracts import get_kind
from sm_workflows.api.control import retry
from sm_workflows.api.start import start_workflow
from sm_workflows.contracts import Run, workflow
from sm_workflows.core import constants as c
from sm_workflows.core import notification_recipients as recip_mod
from sm_workflows.core.notifications import (
    _clean,
    _dedupe_key,
    notify_run_failed,
    register_notification_kinds,
)
from sm_workflows.core.status import RunStatus
from sm_workflows.engine import AdvanceOutcome, advance_run
from sm_workflows.engine.store import load_run
from sm_workflows.engine.sweep import sweep

from tests.engine.support import insert_run

LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_workflows" / "locales"


class _Empty(BaseModel):
    pass


class _Decision(BaseModel):
    approved: bool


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


async def test_run_failed_hides_exception_details_and_gates_admin_link(
    notif_sf, captured_notifications, monkeypatch
):
    secret = "db_password=super-secret-xyz"

    @workflow("t.boom", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, str]:
        del data
        await run.step("explode", lambda: (_ for _ in ()).throw(ValueError(secret)), retries=1)
        return {}

    async def _fake_principal(_db, user_id: str, _tenant: str):
        allowed = {c.PERM_VIEW} if user_id == "viewer-1" else set()
        return SimpleNamespace(has=lambda perm: perm in allowed)

    monkeypatch.setattr(recip_mod, "principal_for", _fake_principal)

    async with notif_sf() as db:
        s_viewer = await start_workflow(db, "t.boom", {}, initiator_user_id="viewer-1")
        s_plain = await start_workflow(db, "t.boom", {}, initiator_user_id="plain-1")
        s_sys = await start_workflow(db, "t.boom", {}, initiator_user_id=None)
        await db.commit()

    assert await advance_run(notif_sf, s_viewer.run_id) is AdvanceOutcome.FAILED
    assert await advance_run(notif_sf, s_plain.run_id) is AdvanceOutcome.FAILED
    assert await advance_run(notif_sf, s_sys.run_id) is AdvanceOutcome.FAILED

    viewer_notes = captured_notifications.for_user("viewer-1")
    assert len(viewer_notes) == 1
    assert viewer_notes[0].kind == c.NOTIF_KIND_RUN_FAILED
    assert viewer_notes[0].link == f"{c.ADMIN_VIEW_PREFIX}/{s_viewer.run_id}"
    assert "explode" in (viewer_notes[0].body or "")
    assert "step_failed" in (viewer_notes[0].body or "")
    assert secret not in (viewer_notes[0].body or "")

    # Diagnostic detail stays on the permission-protected run record.
    async with notif_sf() as db:
        stored = await load_run(db, s_viewer.run_id)
    assert stored is not None
    # Load error from WorkflowRun via SQL to confirm diagnostic message is retained.
    from sm_workflows.models import WorkflowRun
    from sqlalchemy import select
    from sqlmodel import col

    async with notif_sf() as db:
        err = (
            await db.execute(
                select(col(WorkflowRun.error)).where(col(WorkflowRun.id) == s_viewer.run_id)
            )
        ).scalar_one()
    assert secret in err["message"]

    # Initiator without workflows.view gets a safe, link-free notification.
    plain_notes = captured_notifications.for_user("plain-1")
    assert len(plain_notes) == 1
    assert plain_notes[0].link is None
    assert secret not in (plain_notes[0].body or "")

    # Retrying and failing again bumps the fence, so the initiator is notified again.
    async with notif_sf() as db:
        assert await retry(db, s_viewer.run_id) is True
        await db.commit()
    assert await advance_run(notif_sf, s_viewer.run_id) is AdvanceOutcome.FAILED
    assert len(captured_notifications.for_user("viewer-1")) == 2


async def test_sweep_stuck_failure_notifies_initiator(
    notif_sf, clock, captured_notifications, monkeypatch
):
    clock.freeze()
    monkeypatch.setattr(
        recip_mod,
        "principal_for",
        lambda _db, _uid, _t: _async_val(SimpleNamespace(has=lambda perm: perm == c.PERM_VIEW)),
    )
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
    assert "stuck" in (notes[0].body or "")
    assert "no progress" not in (notes[0].body or "")


async def _async_val(val):
    return val


async def test_graceful_noop_when_notifications_missing_or_broken(notif_sf, monkeypatch, caplog):
    @workflow("t.approval_absent", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.approval_absent", {})
        await db.commit()

    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "sm_notifications.contracts", None)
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
        # Approval workflow still parks cleanly when notifications package is absent.
        assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED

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


async def test_failing_recipient_lookup_preserves_parked_wait(notif_sf, monkeypatch, caplog):
    @workflow("t.approval_lookup_err", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", role="manager")
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    async def _broken_lookup(*_args, **_kwargs):
        raise RuntimeError("lookup exploded")
        yield []  # pragma: no cover

    monkeypatch.setattr(
        "sm_workflows.core.notifications.iter_approval_recipient_batches", _broken_lookup
    )

    async with notif_sf() as db:
        started = await start_workflow(db, "t.approval_lookup_err", {})
        await db.commit()

    with caplog.at_level("WARNING", logger="sm_workflows.core.notifications"):
        assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    assert "RuntimeError" in caplog.text


@pytest.mark.parametrize(
    ("raw", "limit", "expected_len"),
    [
        ("a" * 200, 200, 200),
        ("a" * 201, 200, 200),
        ("b" * 2000, 2000, 2000),
        ("b" * 2001, 2000, 2000),
        ("hello\x00world", 200, 10),
    ],
)
def test_clean_boundaries_and_nul_stripping(raw: str, limit: int, expected_len: int):
    cleaned = _clean(raw, limit)
    assert "\0" not in cleaned
    assert len(cleaned) == expected_len


@pytest.mark.parametrize("raw_len", [127, 128, 129])
def test_dedupe_key_boundaries(raw_len: int):
    k1 = _dedupe_key("a" * (raw_len - 2), "1")
    k2 = _dedupe_key("a" * (raw_len - 2), "2")
    assert len(k1) <= 128
    assert len(k2) <= 128
    assert k1 != k2
    if raw_len <= 128:
        assert len(k1) == raw_len
    else:
        assert len(k1) == 128


@pytest.mark.parametrize("block_notifications", [False, True])
def test_workflows_module_imports_cleanly_in_fresh_process(block_notifications: bool):
    blocker = (
        "import sys\n"
        "class _Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'sm_notifications' or name.startswith('sm_notifications.'):\n"
        "            raise ModuleNotFoundError(name)\n"
        "sys.meta_path.insert(0, _Block())\n"
        if block_notifications
        else ""
    )
    script = (
        f"{blocker}"
        "import sm_workflows.module as m\n"
        "from sm_workflows.core.notifications import notifications_available\n"
        f"assert notifications_available() is {not block_notifications!r}\n"
        "assert m.WorkflowsModule is not None\n"
    )
    proc = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
