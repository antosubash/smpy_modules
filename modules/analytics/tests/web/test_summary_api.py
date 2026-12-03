from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import get_db
from simple_module_hosting.auth.csrf import get_csrf_token
from sm_ai.contracts import AiCallError, AiCallResult
from sm_analytics.core.runtime import Runtime
from sm_analytics.core.settings import AnalyticsSettings
from sm_analytics.models import AnalyticsEvent, AnalyticsProperty, AnalyticsSession
from sm_analytics.reporting import summary as summary_mod
from sm_analytics.web.endpoints.admin import router as admin
from sqlalchemy import func, select
from starlette.middleware.sessions import SessionMiddleware


@pytest_asyncio.fixture
async def client(factory):
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-session-secret")

    @app.get("/test-csrf")
    async def csrf(request: Request):
        return {"token": get_csrf_token(request)}

    app.state.sm = SimpleNamespace(
        tenancy=TenancyMode.SINGLE, settings=SimpleNamespace(secret_key="test-secret")
    )
    app.state.sm_analytics = Runtime(AnalyticsSettings(geo_enabled=False))

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.tenant_id = request.headers.get("test-tenant", "default")
        request.state.user = SimpleNamespace(
            id="admin", roles=["admin"], permissions=[], scopes=None
        )
        request.state.resolved_permissions = set(
            request.headers.get("test-permissions", "*").split(",")
        )
        return await call_next(request)

    async def database():
        async with factory() as db:
            yield db
            await db.commit()

    app.dependency_overrides[get_db] = database
    app.include_router(admin, prefix="/api/analytics")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://example.com"
    ) as value:
        value.headers["X-CSRF-Token"] = (await value.get("/test-csrf")).json()["token"]
        yield value


@pytest.mark.asyncio
async def test_summary_sends_only_aggregates_for_current_and_previous_period_and_stores_nothing(
    client, factory, monkeypatch
):
    prop_id = str(uuid4())
    secret_event_id = str(uuid4())
    secret_visitor = "visitor-hash-never-send"
    secret_session = "session-hash-never-send"

    async with factory() as db:
        db.add(
            AnalyticsProperty(
                id=prop_id,
                tenant_id="default",
                name="Marketing Site",
                kind="public",
                origins=["https://example.com"],
                enabled=True,
            )
        )
        await db.flush()
        db.add_all(
            [
                AnalyticsSession(
                    id=secret_session,
                    tenant_id="default",
                    property_id=prop_id,
                    visitor=secret_visitor,
                ),
                AnalyticsSession(id="s2", tenant_id="default", property_id=prop_id, visitor="v2"),
                AnalyticsSession(id="s1", tenant_id="default", property_id=prop_id, visitor="v1"),
                AnalyticsSession(
                    id="other-s", tenant_id="other", property_id=prop_id, visitor="other-v"
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                AnalyticsEvent(
                    tenant_id="default",
                    property_id=prop_id,
                    event_id=secret_event_id,
                    kind="pageview",
                    path="/pricing",
                    referrer="https://search.example",
                    visitor=secret_visitor,
                    session_id=secret_session,
                    created_at=datetime(2026, 11, 5, 12, 0, tzinfo=UTC),
                ),
                AnalyticsEvent(
                    tenant_id="default",
                    property_id=prop_id,
                    event_id=str(uuid4()),
                    kind="pageview",
                    path="/pricing",
                    referrer="https://search.example",
                    visitor="v2",
                    session_id="s2",
                    created_at=datetime(2026, 11, 6, 12, 0, tzinfo=UTC),
                ),
                AnalyticsEvent(
                    tenant_id="default",
                    property_id=prop_id,
                    event_id=str(uuid4()),
                    kind="event",
                    path="/pricing",
                    name="signup",
                    visitor="v2",
                    session_id="s2",
                    created_at=datetime(2026, 11, 6, 12, 5, tzinfo=UTC),
                ),
                AnalyticsEvent(
                    tenant_id="default",
                    property_id=prop_id,
                    event_id=str(uuid4()),
                    kind="pageview",
                    path="/docs",
                    visitor="v1",
                    session_id="s1",
                    created_at=datetime(2026, 10, 29, 10, 0, tzinfo=UTC),
                ),
                AnalyticsEvent(
                    tenant_id="other",
                    property_id=prop_id,
                    event_id=str(uuid4()),
                    kind="pageview",
                    path="/secret-tenant-path",
                    visitor="other-v",
                    session_id="other-s",
                    created_at=datetime(2026, 11, 5, 12, 0, tzinfo=UTC),
                ),
            ]
        )
        await db.commit()

    mock_call = AsyncMock(
        return_value=AiCallResult(
            output="  Pageviews doubled from 1 to 2 compared with the previous 7 days.  ",
            model_name="fast-test-model",
        )
    )
    import sm_ai.contracts

    monkeypatch.setattr(sm_ai.contracts, "call", mock_call)

    response = await client.post(
        f"/api/analytics/properties/{prop_id}/report/summary",
        json={"start": "2026-11-02", "end": "2026-11-08", "locale": "en"},
        headers={"test-permissions": "analytics.view"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == {
        "summary": "Pageviews doubled from 1 to 2 compared with the previous 7 days.",
        "model": "fast-test-model",
        "period": {"start": "2026-11-02", "end": "2026-11-08"},
        "previous_period": {"start": "2026-10-26", "end": "2026-11-01"},
    }

    mock_call.assert_awaited_once()
    call_args, call_kwargs = mock_call.await_args
    prompt = call_args[0]
    assert call_args[1] is str
    assert call_kwargs["tier"] == "fast"
    assert call_kwargs["source"] == "analytics:report_summary"
    assert "request_charge" in call_kwargs

    for forbidden in (secret_event_id, secret_visitor, secret_session, "/secret-tenant-path"):
        assert forbidden not in prompt

    payload = json.loads(prompt.split("Report aggregates (JSON):\n", 1)[1])
    assert payload["current_period"]["totals"] == {
        "pageviews": 2,
        "events": 1,
        "visitors": 2,
        "sessions": 2,
    }
    assert payload["previous_period"]["totals"] == {
        "pageviews": 1,
        "events": 0,
        "visitors": 1,
        "sessions": 1,
    }
    assert payload["changes"]["pageviews"] == {
        "current": 2,
        "previous": 1,
        "delta": 1,
        "percent_change": 100.0,
    }

    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(AnalyticsEvent)) == 5


@pytest.mark.asyncio
async def test_summary_enforces_tenancy_permissions_csrf_and_date_bounds(client, monkeypatch):
    prop = (
        await client.post(
            "/api/analytics/properties",
            json={"name": "Site", "origins": ["https://example.com"]},
        )
    ).json()
    mock_call = AsyncMock(return_value=AiCallResult(output="Ok", model_name="fast"))
    import sm_ai.contracts

    monkeypatch.setattr(sm_ai.contracts, "call", mock_call)

    url = f"/api/analytics/properties/{prop['id']}/report/summary"
    body = {"start": "2026-11-02", "end": "2026-11-08"}

    assert (await client.post(url, json=body, headers={"test-tenant": "other"})).status_code == 404
    assert (
        await client.post(url, json=body, headers={"test-permissions": "unrelated"})
    ).status_code == 403
    assert (
        await client.post(url, json={"start": "2026-11-09", "end": "2026-11-08"})
    ).status_code == 422

    csrf_token = client.headers.pop("X-CSRF-Token")
    assert (await client.post(url, json=body)).status_code == 403
    client.headers["X-CSRF-Token"] = csrf_token
    mock_call.assert_not_awaited()

    min_res = await client.post(url, json={"end": "0001-01-01"})
    assert min_res.status_code == 200
    assert min_res.json()["previous_period"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        ("ai_not_configured", 503),
        ("quota_exceeded", 402),
        ("invalid_output", 502),
        ("ai_error", 502),
    ],
)
async def test_summary_maps_ai_call_errors(client, monkeypatch, code, expected_status):
    prop = (
        await client.post(
            "/api/analytics/properties",
            json={"name": "Site", "origins": ["https://example.com"]},
        )
    ).json()
    import sm_ai.contracts

    monkeypatch.setattr(sm_ai.contracts, "call", AsyncMock(side_effect=AiCallError(code)))
    response = await client.post(
        f"/api/analytics/properties/{prop['id']}/report/summary",
        json={"start": "2026-11-02", "end": "2026-11-08"},
    )
    assert response.status_code == expected_status
    assert response.json()["detail"] == code


@pytest.mark.asyncio
async def test_summary_gracefully_handles_absent_sm_ai(client, monkeypatch):
    prop = (
        await client.post(
            "/api/analytics/properties",
            json={"name": "Site", "origins": ["https://example.com"]},
        )
    ).json()
    monkeypatch.setattr(summary_mod, "ai_installed", lambda: False)

    dep = summary_mod.ai_request_dependency()
    assert await dep.dependency() is None

    response = await client.post(
        f"/api/analytics/properties/{prop['id']}/report/summary",
        json={"start": "2026-11-02", "end": "2026-11-08"},
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "ai_not_configured"
