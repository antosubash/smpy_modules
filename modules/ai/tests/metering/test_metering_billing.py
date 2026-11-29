"""``ai.requests`` metered by a running billing, on a single-tenant host.

The real app (``simple_module_test``'s ``app`` fixture over ``create_app``)
with billing and ai enabled: ai's ``on_startup`` registers the meter, the
plan limits it, and a route guarded by ``RequiresAiRequest`` answers 402
``quota_exceeded`` past the limit and refunds a handler that raised.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from pydantic_ai.exceptions import ModelHTTPError
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from simple_module_hosting.config.settings import Settings
from simple_module_test.db.database import database_url_for_tests
from sm_ai.contracts import RequiresAiRequest

# Billing is optional for ai: a checkout of ai alone has nothing to meter with.
pytest.importorskip("sm_billing.metering.deps")

REPO_ROOT = Path(__file__).resolve().parents[4]
MODULES = ["Auth", "Users", "Permissions", "Settings", "Tenants", "Billing", "Ai"]
PREFIX = "/api/ai-metering-test"


@pytest.fixture(autouse=True)
def _project_root(monkeypatch):
    """The Inertia templates live under the repo root, not this suite's cwd."""
    monkeypatch.setenv("SM_PROJECT_ROOT", str(REPO_ROOT))


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url=database_url_for_tests(),
        environment="testing",
        secret_key="test-secret-key",
        multi_tenant=False,
        auth_provider="users",
        modules_enabled=MODULES,
    )


def _route(app, path: str, endpoint) -> None:
    """Add a test route ahead of the host's catch-alls."""
    app.add_api_route(f"{PREFIX}{path}", endpoint, methods=["POST"])
    app.router.routes.insert(0, app.router.routes.pop())


@pytest.fixture
async def metered(app):
    """The app with metered test routes, and a plan allowing one AI request."""
    from sm_billing.core.constants import PricingModel
    from sm_billing.models import Plan, Subscription

    async def chat(outcome=RequiresAiRequest()):
        return {"used": outcome.used}

    async def provider_down(_=RequiresAiRequest()):
        raise HTTPException(502, "provider unavailable")

    async def provider_error(_=RequiresAiRequest()):
        raise ModelHTTPError(status_code=500, model_name="test", body="boom")

    _route(app, "/chat", chat)
    _route(app, "/down", provider_down)
    _route(app, "/error", provider_error)
    async with app.state.sm.db.session_factory() as session:
        plan = Plan(
            key="ai-one",
            name="AI one",
            pricing_model=PricingModel.FLAT,
            currency="eur",
            limits={"ai.requests": 1},
        )
        session.add(plan)
        await session.flush()
        session.add(Subscription(tenant_id=DEFAULT_TENANT_ID, plan_id=plan.id))
        await session.commit()
    return app


@pytest.fixture
async def http(metered, authenticated_client):
    """The seeded admin's session, on a transport where a handler's non-HTTP
    exception becomes a 500, as it would on a server."""
    transport = httpx.ASGITransport(app=metered, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        cookies=authenticated_client.cookies,
    ) as c:
        yield c


def test_on_startup_registers_the_meter(app):
    meter = app.state.billing_meters.get("ai.requests")
    assert meter is not None
    assert (meter.kind, meter.unit, meter.label_key) == ("counter", "count", "ai.meters.requests")


async def test_the_second_request_answers_402(http):
    first = await http.post(f"{PREFIX}/chat")
    assert first.status_code == 200, first.text
    assert first.json() == {"used": 1}
    refused = await http.post(f"{PREFIX}/chat")
    assert refused.status_code == 402
    body = refused.json()
    assert body["detail"] == "quota_exceeded"
    assert {k: body[k] for k in ("meter", "limit", "used", "requested")} == {
        "meter": "ai.requests",
        "limit": 1,
        "used": 1,
        "requested": 1,
    }
    assert body["resets_at"]


@pytest.mark.parametrize("path", ["/down", "/error"])
async def test_a_provider_failure_does_not_burn_quota(http, path):
    failed = await http.post(f"{PREFIX}{path}")
    assert failed.status_code in (500, 502)
    # Refunded: the one request the plan allows is still there.
    assert (await http.post(f"{PREFIX}/chat")).status_code == 200
    assert (await http.post(f"{PREFIX}/chat")).status_code == 402


async def test_usage_is_charged_to_the_default_tenant(metered, http):
    assert (await http.post(f"{PREFIX}/chat")).status_code == 200
    usage = metered.state.billing_usage
    outcome = await usage.check(DEFAULT_TENANT_ID, "ai.requests")
    assert (outcome.used, outcome.limit) == (1, 1)


@pytest.fixture
async def call_routes(metered, monkeypatch):
    """Exercise the shared call under billing's real dependency and ledger."""
    from pydantic import BaseModel
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel
    from sm_ai import contracts

    state = {"mode": "text", "calls": 0}

    class Count(BaseModel):
        n: int

    async def reply(messages, info):
        state["calls"] += 1
        if state["mode"] == "error":
            raise ModelHTTPError(status_code=503, model_name="test", body="secret")
        if state["mode"] == "invalid":
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"n": "bad"})])
        return ModelResponse(parts=[TextPart("hello")])

    def resolve(**kwargs):
        if state["mode"] == "missing":
            raise contracts.AiNotConfiguredError("chat_model")
        return FunctionModel(reply, model_name="test")

    monkeypatch.setattr(contracts, "resolve_model", resolve)

    async def shared_call(charge=RequiresAiRequest()):
        output_type = Count if state["mode"] == "invalid" else str
        result = await contracts.call("hello", output_type, request_charge=charge)
        return {"output": result.output}

    _route(metered, "/call", shared_call)
    return state


async def test_shared_call_is_charged_once_and_quota_is_stable(http, call_routes):
    response = await http.post(f"{PREFIX}/call", headers={"Idempotency-Key": "call-1"})
    assert response.status_code == 200, response.text
    assert response.json() == {"output": "hello"}
    replay = await http.post(f"{PREFIX}/call", headers={"Idempotency-Key": "call-1"})
    assert replay.status_code == 409
    assert replay.json()["detail"] == "idempotency_replay"
    refused = await http.post(f"{PREFIX}/call", headers={"Idempotency-Key": "call-2"})
    assert refused.status_code == 402
    assert refused.json()["detail"] == "quota_exceeded"
    assert call_routes["calls"] == 1


@pytest.mark.parametrize("mode", ["missing", "error", "invalid"])
async def test_shared_call_failure_refunds_and_spends_request_key(http, call_routes, mode):
    call_routes["mode"] = mode
    failed = await http.post(f"{PREFIX}/call", headers={"Idempotency-Key": "failed"})
    assert failed.status_code == 500
    call_routes["mode"] = "text"
    spent = await http.post(f"{PREFIX}/call", headers={"Idempotency-Key": "failed"})
    assert spent.status_code == 409
    assert spent.json()["detail"] == "idempotency_key_spent"
    fresh = await http.post(f"{PREFIX}/call", headers={"Idempotency-Key": "fresh"})
    assert fresh.status_code == 200, fresh.text
    assert (await http.post(f"{PREFIX}/chat")).status_code == 402


async def test_shared_worker_call_uses_real_billing_and_idempotency(metered, call_routes):
    from sm_ai import contracts

    kwargs = {
        "tenant_id": DEFAULT_TENANT_ID,
        "source": "ai:worker-test",
        "session_factory": metered.state.sm.db.session_factory,
    }
    first = await contracts.call("hello", str, idempotency_key="worker-1", **kwargs)
    replay = await contracts.call("hello", str, idempotency_key="worker-1", **kwargs)
    assert first.output == replay.output == "hello"
    with pytest.raises(contracts.AiCallError) as caught:
        await contracts.call("hello", str, idempotency_key="worker-2", **kwargs)
    assert caught.value.code == "quota_exceeded"
    assert call_routes["calls"] == 2  # billing deduplication is not an execution claim
    usage = await metered.state.billing_usage.check(DEFAULT_TENANT_ID, "ai.requests")
    assert (usage.used, usage.limit) == (1, 1)
