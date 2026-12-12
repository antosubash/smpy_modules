"""Realtime channel authorization, registration, and Celery broadcasts for news."""

from __future__ import annotations

import builtins
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from news import tasks
from news.core import constants, live
from news.core.tenancy import DEFAULT_TENANT, TenancyMode, tenant_scope
from news.models import ArticleTranslationJob, NewsArticle
from news.module import NewsModule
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
    app.state.news = SimpleNamespace(tenancy=tenancy_mode)
    state = SimpleNamespace(tenant_id=tenant_id)
    return SimpleNamespace(app=app, state=state)


def test_policy_conforms_to_resource_policy_and_module_dep() -> None:
    assert isinstance(live.TRANSLATION_JOB_POLICY, ResourcePolicy)
    assert RealtimeModule().meta.name in NewsModule().meta.optional_depends_on


async def test_authorize_translation_job_checks_key_perm_existence_and_tenant() -> None:
    db_state = await make_db_state()
    try:
        with no_tenant():
            with tenant_scope("acme"):
                async with db_state.session_factory() as db:
                    article = NewsArticle(
                        title="Hello",
                        slug="hello",
                        locale="de",
                        translation_group="g1",
                    )
                    db.add(article)
                    await db.flush()
                    assert article.id is not None
                    job = ArticleTranslationJob(
                        article_id=article.id,
                        target_locale="de",
                        billing_subject="acme",
                        status="running",
                        total_chunks=2,
                        completed_chunks=0,
                    )
                    db.add(job)
                    await db.commit()
                    assert job.id is not None
                    job_id = str(job.id)

            editor = ResourcePrincipal(user_id="u1", permissions=frozenset({constants.PERM_EDIT}))
            anon = ResourcePrincipal(user_id=None, permissions=frozenset({constants.PERM_EDIT}))
            viewer = ResourcePrincipal(user_id="u2", permissions=frozenset({constants.PERM_VIEW}))

            acme_req = _fake_request(db_state, tenant_id="acme", tenancy_mode=TenancyMode.MULTI)
            beta_req = _fake_request(db_state, tenant_id="beta", tenancy_mode=TenancyMode.MULTI)
            no_tenant_req = _fake_request(db_state, tenant_id=None, tenancy_mode=TenancyMode.MULTI)

            assert await live.authorize_translation_job(acme_req, editor, job_id) is True  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, None) is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, "not-an-int") is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, "0") is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, "2147483647") is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, "2147483648") is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, "9" * 18) is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, "9" * 19) is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, editor, "999999") is False  # type: ignore[arg-type]

            # Exact int32 boundary: 2147483647 reaches DB lookup; 2147483648 rejects before DB.
            opened = 0

            def _counting_session():
                nonlocal opened
                opened += 1
                return db_state.session_factory()

            counting_req = _fake_request(
                SimpleNamespace(session_factory=_counting_session),
                tenant_id="acme",
                tenancy_mode=TenancyMode.MULTI,
            )
            assert await live.authorize_translation_job(counting_req, editor, "2147483648") is False  # type: ignore[arg-type]
            assert opened == 0
            assert await live.authorize_translation_job(counting_req, editor, "2147483647") is False  # type: ignore[arg-type]
            assert opened == 1
            assert await live.authorize_translation_job(acme_req, anon, job_id) is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(acme_req, viewer, job_id) is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(beta_req, editor, job_id) is False  # type: ignore[arg-type]
            assert await live.authorize_translation_job(no_tenant_req, editor, job_id) is False  # type: ignore[arg-type]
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
    assert constants.REALTIME_TRANSLATION_CHANNEL in mounted_app.state.sm_realtime.channels
    assert (
        mounted_app.state.sm_realtime.channels[constants.REALTIME_TRANSLATION_CHANNEL].permission
        == constants.PERM_EDIT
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
        live.broadcast_translation_job_sync(
            7, event=constants.REALTIME_EVENT_PROGRESS, tenant_id=DEFAULT_TENANT
        )
        is False
    )


async def test_translation_finalize_and_fail_broadcast_on_committed_transition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from news.content.translation._finalize import fail_job, finalize_job

    events: list[tuple[int, str, str | None]] = []
    monkeypatch.setattr(
        live,
        "broadcast_translation_job_sync",
        lambda job_id, *, event=constants.REALTIME_EVENT_PROGRESS, tenant_id=None: (
            events.append((job_id, event, tenant_id)) or True
        ),
    )
    db_state = await make_db_state()
    try:
        with no_tenant(), tenant_scope("acme"):
            async with db_state.session_factory() as db:
                article = NewsArticle(
                    title="Hello",
                    slug="hello-live",
                    locale="de",
                    translation_group="g-live",
                )
                db.add(article)
                await db.flush()
                assert article.id is not None
                job = ArticleTranslationJob(
                    article_id=article.id,
                    target_locale="de",
                    billing_subject="acme",
                    status="running",
                    version=1,
                    total_chunks=1,
                    completed_chunks=1,
                )
                db.add(job)
                await db.commit()
                assert job.id is not None
                job_id = job.id
                state = {
                    "version": 1,
                    "article_id": article.id,
                    "expected_updated_at": article.updated_at,
                    "chunks_payload": [{"index": 0, "paths": ["title"], "texts": ["Hello"]}],
                    "translated_chunks": {"0": ["Hallo"]},
                    "base_snapshot": {"title": "Hello"},
                }

            async with db_state.session_factory() as db:
                assert (
                    await finalize_job(db, tenant_id="acme", job_id=job_id, state=state) == "done"
                )
            assert events == [(job_id, constants.REALTIME_EVENT_COMPLETED, "acme")]

            # Stale CAS fail_job must not broadcast.
            events.clear()
            async with db_state.session_factory() as db:
                await fail_job(db, tenant_id="acme", job_id=job_id, version=1, code="stale")
            assert events == []

            # Winning CAS fail_job broadcasts failed.
            async with db_state.session_factory() as db:
                await fail_job(db, tenant_id="acme", job_id=job_id, version=2, code="ai_error")
            assert events == [(job_id, constants.REALTIME_EVENT_FAILED, "acme")]
    finally:
        await db_state.engine.dispose()


def test_translate_draft_task_forwards_progress_callbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[int, str, str | None]] = []

    monkeypatch.setattr(tasks, "_worker_session_factory", lambda: object())
    monkeypatch.setattr(
        live,
        "broadcast_translation_job_sync",
        lambda job_id, *, event=constants.REALTIME_EVENT_PROGRESS, tenant_id=None: (
            events.append((job_id, event, tenant_id)) or True
        ),
    )

    async def _fake_run(_factory, *, tenant_id, job_id, on_progress=None, **_kwargs):
        if on_progress is not None:
            on_progress(1, 2)
            on_progress(2, 2)
        return "done"

    from news.content.translation import runner

    monkeypatch.setattr(runner, "run_translation_job_async", _fake_run)
    with no_tenant():
        outcome = tasks.translate_draft("acme", 17)
    assert outcome == "done"
    assert events == [
        (17, constants.REALTIME_EVENT_PROGRESS, "acme"),
        (17, constants.REALTIME_EVENT_PROGRESS, "acme"),
    ]
