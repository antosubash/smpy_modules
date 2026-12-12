"""Realtime channel authorization, registration, and Celery broadcasts for pagebuilder."""

from __future__ import annotations

import builtins
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from pagebuilder import tasks
from pagebuilder.core import live
from pagebuilder.core.permissions import PERM_EDIT, PERM_PUBLISH
from pagebuilder.core.tenancy import DEFAULT_TENANT, TenancyMode, tenant_scope
from pagebuilder.models import MediaAltTextJob
from pagebuilder.module import PagebuilderModule
from pg_support import make_db_state
from simple_module_core.access.resources import ResourcePolicy, ResourcePrincipal
from simple_module_db import no_tenant

sm_realtime = pytest.importorskip("sm_realtime")
from sm_realtime.core.settings import RealtimeServices, RealtimeSettings  # noqa: E402
from sm_realtime.module import RealtimeModule  # noqa: E402


def _fake_request(
    db_state,
    *,
    tenant_id: str | None = None,
    tenancy_mode: TenancyMode = TenancyMode.SINGLE,
):
    app = FastAPI()
    app.state.sm = SimpleNamespace(db=db_state)
    app.state.pagebuilder = SimpleNamespace(tenancy=tenancy_mode)
    state = SimpleNamespace(tenant_id=tenant_id)
    return SimpleNamespace(app=app, state=state)


def test_policy_conforms_to_resource_policy_and_module_dep() -> None:
    assert isinstance(live.BULK_ALT_TEXT_JOB_POLICY, ResourcePolicy)
    assert RealtimeModule().meta.name in PagebuilderModule().meta.optional_depends_on


async def test_authorize_bulk_alt_text_checks_key_perm_existence_and_tenant() -> None:
    db_state = await make_db_state()
    try:
        with no_tenant():
            with tenant_scope("acme"):
                async with db_state.session_factory() as db:
                    db.add(
                        MediaAltTextJob(
                            id="job123",
                            status="running",
                            locale="en",
                            total=2,
                            processed=0,
                            suggestions=[],
                            claimed_asset_ids=[],
                        )
                    )
                    await db.commit()

            editor = ResourcePrincipal(user_id="u1", permissions=frozenset({PERM_EDIT}))
            anon = ResourcePrincipal(user_id=None, permissions=frozenset({PERM_EDIT}))
            pub_only = ResourcePrincipal(user_id="u2", permissions=frozenset({PERM_PUBLISH}))

            acme_req = _fake_request(db_state, tenant_id="acme", tenancy_mode=TenancyMode.MULTI)
            beta_req = _fake_request(db_state, tenant_id="beta", tenancy_mode=TenancyMode.MULTI)
            no_tenant_req = _fake_request(db_state, tenant_id=None, tenancy_mode=TenancyMode.MULTI)

            assert await live.authorize_bulk_alt_text(acme_req, editor, "job123") is True  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(acme_req, editor, None) is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(acme_req, editor, "bad key!") is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(acme_req, editor, "a" * 64) is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(acme_req, editor, "a" * 65) is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(acme_req, editor, "missing") is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(acme_req, anon, "job123") is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(acme_req, pub_only, "job123") is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(beta_req, editor, "job123") is False  # type: ignore[arg-type]
            assert await live.authorize_bulk_alt_text(no_tenant_req, editor, "job123") is False  # type: ignore[arg-type]
    finally:
        await db_state.engine.dispose()


async def test_register_realtime_channel_mounted_idempotent_and_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare_app = FastAPI()
    assert live.register_realtime_channel(bare_app) is False

    mounted_app = FastAPI()
    mounted_app.state.sm_realtime = RealtimeServices(settings=RealtimeSettings())
    assert live.register_realtime_channel(mounted_app) is True
    assert live.REALTIME_BULK_ALT_TEXT_CHANNEL in mounted_app.state.sm_realtime.channels
    assert (
        mounted_app.state.sm_realtime.channels[live.REALTIME_BULK_ALT_TEXT_CHANNEL].permission
        == PERM_EDIT
    )
    assert live.register_realtime_channel(mounted_app) is True

    real_import = builtins.__import__

    def _block_realtime(name, *args, **kwargs):
        if name == "sm_realtime.contracts" or name.startswith("sm_realtime."):
            raise ImportError("realtime not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_realtime)
    assert live.register_realtime_channel(mounted_app) is False
    assert (
        live.broadcast_bulk_alt_text_sync(
            "job123", event=live.REALTIME_EVENT_PROGRESS, tenant_id=DEFAULT_TENANT
        )
        is False
    )


async def test_finish_job_broadcasts_exact_committed_status_only_for_lease_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pagebuilder.media.ai_bulk_store import finish_job

    events: list[tuple[str, str, str | None]] = []
    monkeypatch.setattr(
        live,
        "broadcast_bulk_alt_text_sync",
        lambda job_id, *, event=live.REALTIME_EVENT_PROGRESS, tenant_id=None: (
            events.append((job_id, event, tenant_id)) or True
        ),
    )
    db_state = await make_db_state()
    try:
        with no_tenant(), tenant_scope("acme"):
            async with db_state.session_factory() as db:
                db.add_all(
                    [
                        MediaAltTextJob(
                            id="run-ok",
                            status="running",
                            locale="en",
                            total=1,
                            processed=1,
                            suggestions=[{"asset_id": 1, "suggested_alt_text": "Alt"}],
                            claimed_asset_ids=[1],
                            lease_owner="owner-a",
                        ),
                        MediaAltTextJob(
                            id="run-unfinished",
                            status="running",
                            locale="en",
                            total=2,
                            processed=1,
                            suggestions=[{"asset_id": 1, "suggested_alt_text": "Alt"}],
                            claimed_asset_ids=[1, 2],
                            lease_owner="owner-b",
                        ),
                    ]
                )
                await db.commit()

            # Wrong lease owner does not finalize and must not broadcast.
            await finish_job(
                db_state.session_factory,
                run_id="run-ok",
                tenant_id="acme",
                lease_owner="other-owner",
                top_error=None,
            )
            assert events == []

            # Winning lease owner with all claims recorded broadcasts completed.
            await finish_job(
                db_state.session_factory,
                run_id="run-ok",
                tenant_id="acme",
                lease_owner="owner-a",
                top_error=None,
            )
            assert events == [("run-ok", live.REALTIME_EVENT_COMPLETED, "acme")]

            # Unfinished claim persists failed even with a partial suggestion -> failed.
            events.clear()
            await finish_job(
                db_state.session_factory,
                run_id="run-unfinished",
                tenant_id="acme",
                lease_owner="owner-b",
                top_error=None,
            )
            assert events == [("run-unfinished", live.REALTIME_EVENT_FAILED, "acme")]
    finally:
        await db_state.engine.dispose()


def test_bulk_suggest_task_forwards_progress_callbacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    events: list[tuple[str, str, str | None]] = []

    monkeypatch.setattr(tasks, "_worker_session_factory", lambda: object())
    monkeypatch.setattr(
        tasks,
        "_worker_settings",
        lambda: SimpleNamespace(media_root=str(tmp_path), media_url_prefix="/media"),
    )
    monkeypatch.setattr(
        live,
        "broadcast_bulk_alt_text_sync",
        lambda job_id, *, event=live.REALTIME_EVENT_PROGRESS, tenant_id=None: (
            events.append((job_id, event, tenant_id)) or True
        ),
    )

    async def _fake_run(_factory, *, on_progress=None, **_kwargs):
        if on_progress is not None:
            on_progress(1, 2)
            on_progress(2, 2)
        return {
            "locale": "en",
            "total": 2,
            "processed": 2,
            "suggestions": [{"asset_id": 1, "suggested_alt_text": "Alt"}],
            "error": None,
        }

    from pagebuilder.media import ai_bulk

    monkeypatch.setattr(ai_bulk, "run_bulk_suggest_alt_text_async", _fake_run)
    res = tasks.bulk_suggest_alt_text("acme", "en", "run-42")
    assert res["processed"] == 2
    assert events == [
        ("run-42", live.REALTIME_EVENT_PROGRESS, "acme"),
        ("run-42", live.REALTIME_EVENT_PROGRESS, "acme"),
    ]
