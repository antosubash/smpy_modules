"""HTTP API tests for ``GET /api/ai/usage`` and ``usage_retention_days`` setting."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from simple_module_db.engine.deps import get_db
from sm_ai.core import constants, services, tenancy
from sm_ai.core.settings import AiSettings
from sm_ai.core.tenancy import tenant_scope
from sm_ai.models import AiUsageEvent
from sm_ai.web.endpoints.usage import router as usage_router

from tests.support.ai_api_app import api_client
from tests.support.ai_test_stubs import GrantAll


class _GrantNone(GrantAll):
    PERMISSIONS = frozenset()


@asynccontextmanager
async def _usage_client(session_factory, auth_cls, *, tenant_id: str = "default"):
    app = FastAPI()
    tenancy.configure(app)
    app.add_middleware(auth_cls)

    @app.middleware("http")
    async def _attach_tenant(request, call_next):
        request.state.tenant_id = tenant_id
        return await call_next(request)

    async def _override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    prefixed = APIRouter(prefix=constants.ROUTE_PREFIX_API)
    prefixed.include_router(usage_router)
    app.include_router(prefixed)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_usage_endpoint_requires_manage_permission(usage_db):
    async with _usage_client(usage_db, _GrantNone) as client:
        resp = await client.get("/api/ai/usage")
    assert resp.status_code == 403


async def test_usage_endpoint_returns_tenant_scoped_summary_and_day_filter(usage_db):
    now = datetime.now(UTC)
    async with usage_db() as session:
        with tenant_scope("acme"):
            session.add_all(
                [
                    AiUsageEvent(
                        tenant_id="acme",
                        billing_subject="acme",
                        source="agent:assistant",
                        tier="chat",
                        model_name="claude-opus-5",
                        input_tokens=200,
                        output_tokens=100,
                        latency_ms=500,
                        outcome="ok",
                        created_at=now - timedelta(days=2),
                    ),
                    AiUsageEvent(
                        tenant_id="acme",
                        billing_subject="acme",
                        source="images:classify",
                        tier="vision",
                        model_name="gpt-4o",
                        input_tokens=100,
                        output_tokens=50,
                        latency_ms=300,
                        outcome="ai_error",
                        created_at=now - timedelta(days=20),
                    ),
                ]
            )
            await session.commit()
        with tenant_scope("other"):
            session.add(
                AiUsageEvent(
                    tenant_id="other",
                    billing_subject="other",
                    source="images:classify",
                    tier="vision",
                    model_name="gpt-4o",
                    input_tokens=999,
                    output_tokens=999,
                    latency_ms=100,
                    outcome="ok",
                    created_at=now - timedelta(days=1),
                )
            )
            await session.commit()

    async with _usage_client(usage_db, GrantAll, tenant_id="acme") as c:
        resp30 = await c.get("/api/ai/usage?days=30")
        assert resp30.status_code == 200
        body30 = resp30.json()
        assert body30["calls"] == 2
        assert body30["input_tokens"] == 300
        assert body30["output_tokens"] == 150
        assert body30["error_calls"] == 1
        assert body30["avg_latency_ms"] == 400
        assert len(body30["by_source"]) == 2
        assert len(body30["by_model"]) == 2
        assert [t["tenant_id"] for t in body30["by_tenant"]] == ["acme"]

        resp7 = await c.get("/api/ai/usage?days=7")
        assert resp7.status_code == 200
        body7 = resp7.json()
        assert body7["calls"] == 1
        assert body7["by_source"][0]["source"] == "agent:assistant"

        bad = await c.get("/api/ai/usage?days=0")
        assert bad.status_code == 422


async def test_settings_api_exposes_and_validates_usage_retention_days(monkeypatch):
    async with api_client(
        monkeypatch, GrantAll, secret="test-secret-key", write_through=True
    ) as http:
        res = await http.get("/api/ai/settings")
        assert res.status_code == 200
        assert res.json()["usage_retention_days"] == 90

        upd = await http.put("/api/ai/settings", json={"usage_retention_days": 0})
        assert upd.status_code == 200
        assert upd.json()["usage_retention_days"] == 0

        bad = await http.put("/api/ai/settings", json={"usage_retention_days": -5})
        assert bad.status_code == 422

    # Tolerance on stored negative value in AiSettings
    assert AiSettings(usage_retention_days=-1).usage_retention_days == 90
    services.reset()


async def test_thread_turn_metering_error_preserves_actual_detail_code(usage_db, monkeypatch):
    """TurnMeteringError records ``exc.body['detail']`` instead of hardcoding quota_exceeded."""
    from types import SimpleNamespace

    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel
    from sm_ai.agents.types import AgentDefinition
    from sm_ai.metering.turns import TurnMeteringError
    from sm_ai.web.endpoints import threads as threads_ep
    from sqlmodel import select

    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))
    app = FastAPI()
    tenancy.configure(app)
    app.add_middleware(GrantAll)
    app.state.sm = SimpleNamespace(db=SimpleNamespace(session_factory=usage_db))
    app.state.sm_ai = services.get_app_services(app)
    app.state.sm_ai.agent_registry.register(
        AgentDefinition(
            id="helper",
            title="Helper",
            agent=Agent(FunctionModel(lambda _m, _i: ModelResponse(parts=[TextPart("ok")]))),
            deps_factory=lambda _c: None,
        )
    )

    async def _db():
        async with usage_db() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = _db
    prefixed = APIRouter(prefix=constants.ROUTE_PREFIX_API)
    prefixed.include_router(threads_ep.router)
    app.include_router(prefixed)

    async def fake_charge(*_args, **_kwargs):
        raise TurnMeteringError(409, {"detail": "idempotency_conflict"})

    monkeypatch.setattr(threads_ep, "charge_turn", fake_charge)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post("/api/ai/threads", json={"agent_id": "helper"})
            assert created.status_code == 201
            tid = created.json()["id"]
            resp = await client.post(f"/api/ai/threads/{tid}/messages", json={"content": "hello"})
            assert resp.status_code == 409
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("default"):
            rows = (await session.execute(select(AiUsageEvent))).scalars().all()
    assert len(rows) == 1
    assert rows[0].outcome == "idempotency_conflict"
    assert rows[0].source == "agent:helper"
