"""Regression tests for Codex review findings on AI usage logging (#389)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from simple_module_db.scoping.query_filter import EngineTenancy, bind_engine_policy
from sm_ai import contracts
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import AgentDefinition, AgentRuntimeError, AiRequestContext
from sm_ai.core import services
from sm_ai.core.settings import AiSettings
from sm_ai.core.tenancy import install_guard, tenant_scope
from sm_ai.models import AiThread, AiUsageEvent, Base
from sm_ai.threads.retention import purge_expired_threads_all_tenants
from sm_ai.usage import (
    purge_expired_usage_all_tenants,
    query_usage_summary,
    record_usage,
)
from sm_ai.usage.logger import dispose_own_engine
from sqlmodel import select


async def test_strict_tenancy_allows_cross_tenant_summary_and_retention(tmp_path):
    """Finding 1: both ``all_tenants`` and ``ai_all_tenants`` exemptions are set."""
    db_path = tmp_path / "strict_usage.db"
    state = init_db(f"sqlite+aiosqlite:///{db_path}")
    attach_session_listeners(state.sync_session_class)
    bind_engine_policy(
        state.engine.sync_engine,
        EngineTenancy(tenant_strict=True, default_tenant_id="default"),
    )
    install_guard(state.sync_session_class)
    async with state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    try:
        for tid in ("acme", "beta"):
            with tenant_scope(tid):
                async with state.session_factory() as session:
                    session.add(
                        AiUsageEvent(
                            tenant_id=tid,
                            source="job:old",
                            created_at=now - timedelta(days=100),
                        )
                    )
                    session.add(
                        AiUsageEvent(
                            tenant_id=tid,
                            source="job:new",
                            created_at=now - timedelta(days=1),
                        )
                    )
                    session.add(
                        AiThread(
                            tenant_id=tid,
                            user_id="u1",
                            agent_id="a1",
                            status="idle",
                            updated_at=now - timedelta(days=100),
                        )
                    )
                    await session.commit()

        async with state.session_factory() as session:
            summary = await query_usage_summary(session, days=30, cross_tenant=True, now=now)
        assert summary.calls == 2
        assert {b.tenant_id for b in summary.by_tenant} == {"acme", "beta"}

        purged_threads = await purge_expired_threads_all_tenants(
            state.session_factory, older_than_days=90, now=now
        )
        assert purged_threads == {"tenants": 2, "deleted": 2}

        purged = await purge_expired_usage_all_tenants(
            state.session_factory, older_than_days=90, now=now
        )
        assert purged == {"tenants": 2, "deleted": 2}
    finally:
        await state.engine.dispose()


async def test_per_user_billing_keeps_data_tenant_separate_from_billing_subject(
    usage_db, monkeypatch
):
    """Finding 2: ``tenant_id='user:<id>'`` writes to bound/default tenant, not ``user:<id>``."""
    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))
    monkeypatch.setattr(
        contracts,
        "resolve_model",
        lambda **_kw: FunctionModel(
            lambda _m, _i: ModelResponse(parts=[TextPart("ok")]),
            model_name="m-user",
        ),
    )

    async def admit(*_args, **_kwargs):
        return True

    monkeypatch.setattr(contracts, "consume_requests", admit)
    try:
        await contracts.call(
            "hi",
            str,
            tenant_id="user:u-42",
            idempotency_key="k1",
            source="images:classify",
            session_factory=usage_db,
        )
        with tenant_scope("acme"):
            await contracts.call(
                "hi",
                str,
                tenant_id="user:u-99",
                idempotency_key="k2",
                source="images:classify",
                session_factory=usage_db,
            )
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("default"):
            default_rows = (await session.execute(select(AiUsageEvent))).scalars().all()
        with tenant_scope("acme"):
            acme_rows = (await session.execute(select(AiUsageEvent))).scalars().all()
    assert [(r.tenant_id, r.billing_subject) for r in default_rows] == [("default", "user:u-42")]
    assert [(r.tenant_id, r.billing_subject) for r in acme_rows] == [("acme", "user:u-99")]


async def test_headless_worker_falls_back_to_own_factory_without_stray_sqlite(
    tmp_path, monkeypatch
):
    """Finding 3: headless workers write via ``SM_DATABASE_URL``; missing SQLite no-ops."""
    services.reset()
    missing_path = tmp_path / "does_not_exist.db"
    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{missing_path}")
    assert await record_usage(source="worker:missing", model_name="m") is False
    assert not missing_path.exists()

    db_path = tmp_path / "headless.db"
    state = init_db(f"sqlite+aiosqlite:///{db_path}")
    async with state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await state.engine.dispose()

    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    try:
        assert await record_usage(source="worker:ok", model_name="m", input_tokens=9) is True
    finally:
        await dispose_own_engine()

    verify = init_db(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with verify.session_factory() as session:
            with tenant_scope("default"):
                rows = (await session.execute(select(AiUsageEvent))).scalars().all()
        assert len(rows) == 1
        assert rows[0].source == "worker:ok" and rows[0].input_tokens == 9
    finally:
        await verify.engine.dispose()


async def test_failed_agent_run_preserves_consumed_tokens(usage_db):
    """Finding 4: multi-step failure logs tokens consumed in prior steps."""
    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))
    step = {"n": 0}

    def reply(_messages, _info):
        step["n"] += 1
        if step["n"] == 1:
            return ModelResponse(
                parts=[ToolCallPart("ping", {})],
                usage=RequestUsage(input_tokens=40, output_tokens=12),
                model_name="m-fail",
            )
        raise ModelHTTPError(status_code=503, model_name="m-fail", body="down")

    agent: Agent[None, str] = Agent(FunctionModel(reply, model_name="m-fail"))

    @agent.tool_plain
    def ping() -> str:
        return "pong"

    defn = AgentDefinition(
        id="multi", title="Multi", agent=agent, deps_factory=lambda _c: None
    )
    ctx = AiRequestContext(tenant_id="acme", user_id="u1")
    try:
        with pytest.raises(AgentRuntimeError) as caught:
            await run_agent(defn, "go", context=ctx)
        assert caught.value.code == "ai_error"
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("acme"):
            rows = (await session.execute(select(AiUsageEvent))).scalars().all()
    assert len(rows) == 1
    assert rows[0].outcome == "ai_error"
    assert rows[0].input_tokens == 40
    assert rows[0].output_tokens == 12


async def test_cancelled_run_and_disconnected_stream_record_cancelled_events(usage_db):
    """Finding 5: ``CancelledError`` and ``GeneratorExit`` still write ``cancelled`` events."""
    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))
    entered = asyncio.Event()

    async def slow_reply(_messages, _info):
        entered.set()
        await asyncio.sleep(5)
        return ModelResponse(parts=[TextPart("late")])

    async def slow_stream(_messages, _info):
        yield "part-1"
        await asyncio.sleep(5)
        yield "part-2"

    defn = AgentDefinition(
        id="slow",
        title="Slow",
        agent=Agent(FunctionModel(slow_reply, stream_function=slow_stream, model_name="m-slow")),
        deps_factory=lambda _c: None,
    )
    ctx = AiRequestContext(tenant_id="acme", user_id="u1")
    try:
        task = asyncio.create_task(run_agent(defn, "hi", context=ctx))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        gen = stream_agent(defn, "hi", context=ctx)
        await gen.__anext__()  # RUN_STARTED
        await gen.__anext__()  # first text chunk
        await gen.aclose()
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("acme"):
            rows = (await session.execute(select(AiUsageEvent))).scalars().all()
    assert len(rows) == 2
    assert all(r.outcome == "cancelled" and r.source == "agent:slow" for r in rows)


async def test_slow_telemetry_does_not_fail_successful_stream(usage_db, monkeypatch):
    """Finding 6: telemetry runs outside ``asyncio.timeout``."""
    from sm_ai.usage import agent_hooks

    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))
    real_record = agent_hooks.record_usage

    async def slow_record(**kwargs):
        await asyncio.sleep(0.2)
        return await real_record(**kwargs)

    monkeypatch.setattr(agent_hooks, "record_usage", slow_record)

    async def fast_stream(_messages, _info):
        yield "ok"

    defn = AgentDefinition(
        id="fast",
        title="Fast",
        agent=Agent(FunctionModel(lambda _m, _i: ModelResponse(parts=[TextPart("ok")]),
                                  stream_function=fast_stream, model_name="m-fast")),
        deps_factory=lambda _c: None,
    )
    ctx = AiRequestContext(tenant_id="acme", user_id="u1")
    try:
        chunks = [
            c async for c in stream_agent(defn, "hi", context=ctx, timeout_seconds=0.1)
        ]
    finally:
        services.reset()

    assert any(c.get("type") == "RUN_FINISHED" for c in chunks)
    assert not any(c.get("type") == "RUN_ERROR" for c in chunks)
