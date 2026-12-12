"""Unit tests for AI notifications isolation, link safety, worker fallback, and failure guards."""

from __future__ import annotations

import builtins
import importlib
from typing import Any

import pytest_asyncio
from pydantic_ai import Agent, ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from sm_ai.agents.runtime import run_agent
from sm_ai.agents.types import AgentDefinition, AiRequestContext
from sm_ai.core import constants, services
from sm_ai.core import notifications as ai_notifications
from sm_ai.core.settings import AiSettings
from sm_ai.core.tenancy import install_guard, tenant_scope
from sm_ai.models import Base as AiBase
from sm_notifications.models import Base as NotifBase
from sm_notifications.models import Notification
from sqlalchemy import select


@pytest_asyncio.fixture
async def notif_db(tmp_path, monkeypatch):
    """Isolated async SQLite DB with notifications tables and eager-kick suppressed."""
    db_path = tmp_path / "ai_notif_iso.db"
    state = init_db(f"sqlite+aiosqlite:///{db_path}")
    attach_session_listeners(state.sync_session_class)
    install_guard(state.sync_session_class)
    async with state.engine.begin() as conn:
        await conn.run_sync(AiBase.metadata.create_all)
        await conn.run_sync(NotifBase.metadata.create_all)
    notify_mod = importlib.import_module("sm_notifications.contracts.notify")
    monkeypatch.setattr(notify_mod, "kick_after_commit", lambda _db: None)
    monkeypatch.setattr(notify_mod.live, "after_commit", lambda _db, _users: None)
    svc = services.AiServices(settings=AiSettings())
    svc.session_factory = state.session_factory
    prev = services._current
    services.install(svc)
    try:
        yield state.session_factory
    finally:
        services._current = prev
        await state.engine.dispose()


def _text_model(reply: str = "done") -> FunctionModel:
    def _fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(reply)])

    return FunctionModel(_fn)


def _defn(title: str = "Demo Agent") -> AgentDefinition[None]:
    return AgentDefinition(
        id="demo.agent",
        title=title,
        agent=Agent(deps_type=None),
        deps_factory=lambda _ctx: None,
    )


def _ctx(*, tenant_id: str = "default", user_id: str = "user-1") -> AiRequestContext:
    return AiRequestContext(tenant_id=tenant_id, user_id=user_id)


async def _all_notifications(factory: Any, tenant_id: str) -> list[Notification]:
    with tenant_scope(tenant_id):
        async with factory() as db:
            rows = await db.execute(select(Notification))
            return list(rows.scalars().all())


async def test_missing_or_blank_recipient_is_skipped(notif_db):
    defn = _defn()
    for blank in ("", "   "):
        await run_agent(
            defn,
            "hi",
            context=_ctx(user_id=blank),
            model=_text_model(),
            notify_after_seconds=0.0,
        )
    assert await _all_notifications(notif_db, "default") == []


async def test_unsafe_links_are_dropped_to_none(notif_db):
    defn = _defn()
    for bad_link in ("https://evil.example/steal", "//evil.example/x", "/chat/\nheader"):
        await run_agent(
            defn,
            "hi",
            context=_ctx(),
            model=_text_model(),
            notify_after_seconds=0.0,
            notify_link=bad_link,
        )
    rows = await _all_notifications(notif_db, "default")
    assert len(rows) == 3
    assert all(r.link is None for r in rows)


async def test_tenant_isolation_and_invalid_tenant_rejected(notif_db):
    defn = _defn()
    await run_agent(
        defn,
        "org a",
        context=_ctx(tenant_id="org-a", user_id="user-a"),
        model=_text_model(),
        run_id="run-org-a",
        notify_after_seconds=0.0,
    )
    await run_agent(
        defn,
        "invalid tenant",
        context=_ctx(tenant_id="bad tenant!", user_id="user-x"),
        model=_text_model(),
        run_id="run-bad-tenant",
        notify_after_seconds=0.0,
    )
    assert len(await _all_notifications(notif_db, "org-a")) == 1
    assert await _all_notifications(notif_db, "org-b") == []
    assert await _all_notifications(notif_db, "default") == []


async def test_worker_fallback_calls_notify_in_worker(monkeypatch):
    calls: list[dict[str, Any]] = []

    async def _fake_worker(**kwargs: Any) -> list[str]:
        calls.append(kwargs)
        return ["id-1"]

    prev = services._current
    services._current = None
    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _fake_worker)
    try:
        await run_agent(
            _defn(title="Worker Agent"),
            "work",
            context=_ctx(tenant_id="org-w", user_id="user-w"),
            model=_text_model(),
            run_id="run-worker-1",
            notify_after_seconds=0.0,
            notify_link="/chat/?thread=w1",
        )
    finally:
        services._current = prev

    assert len(calls) == 1
    assert calls[0]["tenant_id"] == "org-w"
    assert calls[0]["recipients"] == ["user-w"]
    assert calls[0]["kind"] == constants.NOTIFICATION_KIND_JOB_FINISHED
    assert calls[0]["link"] == "/chat/?thread=w1"
    assert calls[0]["dedupe_key"] == f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:run-worker-1"


async def test_graceful_noop_when_notifications_missing_or_raises(monkeypatch):
    real_import = builtins.__import__

    def _block_notifications(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sm_notifications" or name.startswith("sm_notifications."):
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_notifications)
    assert ai_notifications.register_notification_kinds() is False
    res = await run_agent(
        _defn(),
        "still works",
        context=_ctx(),
        model=_text_model("ok"),
        notify_after_seconds=0.0,
    )
    assert res.status == "completed"

    monkeypatch.setattr(builtins, "__import__", real_import)

    async def _boom(**_kwargs: Any) -> list[str]:
        raise RuntimeError("db offline")

    prev = services._current
    services._current = None
    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _boom)
    try:
        res2 = await run_agent(
            _defn(),
            "still works on error",
            context=_ctx(),
            model=_text_model("ok"),
            notify_after_seconds=0.0,
        )
        assert res2.status == "completed"
    finally:
        services._current = prev
