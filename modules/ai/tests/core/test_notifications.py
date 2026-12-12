"""Unit tests for AI long-job notifications: registration, completion, failure, links, dedupe."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest_asyncio
from pydantic_ai import Agent, DeferredToolRequests, ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import AgentDefinition, AgentRuntimeError, AiRequestContext
from sm_ai.core import constants, services
from sm_ai.core import notifications as ai_notifications
from sm_ai.core.settings import AiSettings
from sm_ai.core.tenancy import install_guard, tenant_scope
from sm_ai.models import Base as AiBase
from sm_ai.module import AiModule
from sm_notifications.contracts import get_kind
from sm_notifications.models import Base as NotifBase
from sm_notifications.models import Notification
from sm_notifications.module import NotificationsModule
from sqlalchemy import select

_LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_ai" / "locales"


def _resolve_dotted(catalogue: dict[str, Any], key: str) -> str | None:
    node: Any = catalogue
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, str) else None


@pytest_asyncio.fixture
async def notif_db(tmp_path, monkeypatch):
    """Isolated async SQLite DB with notifications tables and eager-kick suppressed."""
    db_path = tmp_path / "ai_notif.db"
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

    async def _stream_fn(_messages: list[ModelMessage], _info: AgentInfo):
        yield reply

    return FunctionModel(_fn, stream_function=_stream_fn)


def _failing_model(message: str = "provider exploded") -> FunctionModel:
    def _fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        raise RuntimeError(message)

    async def _stream_fn(_messages: list[ModelMessage], _info: AgentInfo):
        if False:  # pragma: no cover - make async generator
            yield ""
        raise RuntimeError(message)

    return FunctionModel(_fn, stream_function=_stream_fn)


def _defn(
    agent_id: str = "demo.agent",
    title: str = "Demo Agent",
    *,
    thread_url: Any = None,
) -> AgentDefinition[None]:
    return AgentDefinition(
        id=agent_id,
        title=title,
        agent=Agent(deps_type=None),
        deps_factory=lambda _ctx: None,
        thread_url=thread_url,
    )


def _ctx(*, tenant_id: str = "default", user_id: str = "user-1") -> AiRequestContext:
    return AiRequestContext(tenant_id=tenant_id, user_id=user_id)


async def _all_notifications(factory: Any, tenant_id: str) -> list[Notification]:
    with tenant_scope(tenant_id):
        async with factory() as db:
            rows = await db.execute(select(Notification))
            return list(rows.scalars().all())


def test_import_time_kind_registration_and_locale_keys():
    """Kinds are registered at import time and every label_key exists in en & de."""
    assert NotificationsModule().meta.name in AiModule().meta.optional_depends_on
    assert ai_notifications.register_notification_kinds() is True

    en = json.loads((_LOCALES_DIR / "en.json").read_text(encoding="utf-8"))
    de = json.loads((_LOCALES_DIR / "de.json").read_text(encoding="utf-8"))

    for key, expected_label_key in (
        (
            constants.NOTIFICATION_KIND_JOB_FINISHED,
            constants.NOTIFICATION_KIND_JOB_FINISHED_LABEL_KEY,
        ),
        (
            constants.NOTIFICATION_KIND_JOB_FAILED,
            constants.NOTIFICATION_KIND_JOB_FAILED_LABEL_KEY,
        ),
    ):
        kind = get_kind(key)
        assert kind.label_key == expected_label_key
        assert kind.label
        assert expected_label_key.startswith(f"{constants.LOCALE_NAMESPACE}.")
        rel_key = expected_label_key.removeprefix(f"{constants.LOCALE_NAMESPACE}.")
        assert _resolve_dotted(en, rel_key)
        assert _resolve_dotted(de, rel_key)


async def test_run_agent_notifies_on_long_completion_with_relative_link(notif_db):
    defn = _defn(thread_url=lambda tid: f"/chat/?thread={tid}")
    result = await run_agent(
        defn,
        "summarise this",
        context=_ctx(user_id="user-42"),
        thread_id="th-9",
        model=_text_model("summary"),
        run_id="run-finish-1",
        notify_after_seconds=0.0,
    )
    assert result.status == "completed"
    rows = await _all_notifications(notif_db, "default")
    assert len(rows) == 1
    assert rows[0].user_id == "user-42"
    assert rows[0].kind == constants.NOTIFICATION_KIND_JOB_FINISHED
    assert rows[0].title == "Demo Agent finished"
    assert rows[0].link == "/chat/?thread=th-9"
    assert rows[0].dedupe_key == f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:run-finish-1"


async def test_stream_agent_notifies_on_long_completion_and_failure(notif_db):
    defn = _defn(title="Workspace Assistant", thread_url=lambda tid: f"/chat/?thread={tid}")
    chunks = [
        c
        async for c in stream_agent(
            defn,
            "hello",
            context=_ctx(user_id="user-7"),
            thread_id="th-stream",
            model=_text_model("ok"),
            run_id="run-stream-ok",
            notify_after_seconds=0.0,
        )
    ]
    assert any(c.get("type") == "RUN_FINISHED" for c in chunks)

    err_chunks = [
        c
        async for c in stream_agent(
            defn,
            "boom",
            context=_ctx(user_id="user-7"),
            thread_id="th-stream",
            model=_failing_model("upstream timeout"),
            run_id="run-stream-fail",
            notify_after_seconds=0.0,
        )
    ]
    assert any(c.get("type") == "RUN_ERROR" for c in err_chunks)

    rows = await _all_notifications(notif_db, "default")
    by_kind = {r.kind: r for r in rows}
    assert set(by_kind) == {
        constants.NOTIFICATION_KIND_JOB_FINISHED,
        constants.NOTIFICATION_KIND_JOB_FAILED,
    }
    assert by_kind[constants.NOTIFICATION_KIND_JOB_FINISHED].link == "/chat/?thread=th-stream"
    assert by_kind[constants.NOTIFICATION_KIND_JOB_FAILED].title == "Workspace Assistant failed"
    assert by_kind[constants.NOTIFICATION_KIND_JOB_FAILED].body == "Agent execution failed."
    assert by_kind[constants.NOTIFICATION_KIND_JOB_FAILED].link == "/chat/?thread=th-stream"


async def test_short_run_and_disabled_threshold_do_not_notify(notif_db):
    defn = _defn()
    await run_agent(defn, "quick", context=_ctx(), model=_text_model(), run_id="run-short")
    await run_agent(
        defn,
        "disabled",
        context=_ctx(),
        model=_text_model(),
        run_id="run-disabled",
        notify_after_seconds=-1.0,
    )
    assert await _all_notifications(notif_db, "default") == []


async def test_cancelled_error_does_not_notify(notif_db):
    prep = SimpleNamespace(
        run_id="run-cancel-1",
        agent_id="demo.agent",
        agent_title="Demo Agent",
        notification_link="/chat/?thread=t1",
        notify_after_seconds=0.0,
    )
    err = AgentRuntimeError("cancelled", "Cancelled by user")
    sent = await ai_notifications.notify_long_run_failed(
        prep, err=err, context=_ctx(), started=0.0
    )
    assert sent is False
    assert await _all_notifications(notif_db, "default") == []


async def test_awaiting_approval_notifies_with_approval_title(notif_db):
    prep = SimpleNamespace(
        run_id="run-hitl-1",
        agent_id="demo.agent",
        agent_title="Workspace Assistant",
        notification_link="/chat/?thread=t-hitl",
        notify_after_seconds=0.0,
    )
    result = SimpleNamespace(status="awaiting_approval", output=DeferredToolRequests())
    sent = await ai_notifications.notify_long_run_finished(
        prep, result=result, context=_ctx(user_id="user-hitl"), started=0.0
    )
    assert sent is True
    rows = await _all_notifications(notif_db, "default")
    assert len(rows) == 1
    assert rows[0].title == "Workspace Assistant is waiting for approval"
    assert rows[0].link == "/chat/?thread=t-hitl"


async def test_deduplication_by_run_id(notif_db):
    defn = _defn()
    for _ in range(2):
        await run_agent(
            defn,
            "repeat",
            context=_ctx(user_id="user-dup"),
            model=_text_model(),
            run_id="same-run-id",
            notify_after_seconds=0.0,
        )
    rows = await _all_notifications(notif_db, "default")
    assert len(rows) == 1
    assert rows[0].dedupe_key == f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:same-run-id"
