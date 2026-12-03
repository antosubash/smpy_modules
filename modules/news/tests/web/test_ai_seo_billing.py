"""Billing charge and refund regression tests for news AI SEO/excerpt suggestions (#392)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from simple_module_hosting.auth.csrf import CSRF_HEADER
from simple_module_hosting.config.settings import Settings
from simple_module_test.db.database import database_url_for_tests
from sm_ai.contracts import AiCallError, AiCallResult

pytest.importorskip("sm_billing.metering.deps")

REPO_ROOT = Path(__file__).resolve().parents[4]
MODULES = ["Auth", "Users", "Permissions", "Settings", "Tenants", "Billing", "Ai", "News"]

_SAMPLE_BODY = {
    "content": [{"type": "Paragraph", "props": {"text": "New climate policy announced."}}],
    "root": {"props": {}},
}


@pytest.fixture(autouse=True)
def _project_root(monkeypatch):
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


@pytest.fixture
async def metered_news(app):
    from news.models import NewsArticle
    from sm_billing.core.constants import PricingModel
    from sm_billing.models import Plan, Subscription

    async with app.state.sm.db.session_factory() as session:
        plan = Plan(
            key="news-ai-one",
            name="News AI one",
            pricing_model=PricingModel.FLAT,
            currency="eur",
            limits={"ai.requests": 1},
        )
        session.add(plan)
        await session.flush()
        session.add(Subscription(tenant_id=DEFAULT_TENANT_ID, plan_id=plan.id, status="active"))

        empty_art = NewsArticle(
            tenant_id=DEFAULT_TENANT_ID,
            title="Empty",
            slug="empty-art",
            draft_data={},
        )
        full_art = NewsArticle(
            tenant_id=DEFAULT_TENANT_ID,
            title="Climate Policy",
            slug="climate-policy",
            draft_data=_SAMPLE_BODY,
        )
        session.add_all([empty_art, full_art])
        await session.commit()
        await session.refresh(empty_art)
        await session.refresh(full_art)
        return app, empty_art.id, full_art.id


@pytest.mark.asyncio
async def test_empty_body_and_provider_error_refund_then_quota_enforced(
    metered_news, authenticated_client, monkeypatch
):
    _app, empty_id, full_id = metered_news
    # Obtain a valid CSRF token from an authenticated Inertia console response.
    csrf_res = await authenticated_client.get(
        "/admin/news/",
        headers={"X-Inertia": "true", "X-Inertia-Version": "1.0"},
    )
    assert csrf_res.status_code == 200, csrf_res.text
    headers = {CSRF_HEADER: csrf_res.json()["props"]["csrfToken"]}

    # 1. Empty draft body -> 422 before AI call; charge must be refunded.
    r_empty = await authenticated_client.post(
        f"/api/news/articles/{empty_id}/suggest-seo",
        json={"field": "excerpt"},
        headers=headers,
    )
    assert r_empty.status_code == 422

    # 2. Provider failure -> 502; charge must be refunded.
    monkeypatch.setattr("sm_ai.contracts.call", AsyncMock(side_effect=AiCallError("ai_error")))
    r_fail = await authenticated_client.post(
        f"/api/news/articles/{full_id}/suggest-seo",
        json={"field": "excerpt"},
        headers=headers,
    )
    assert r_fail.status_code == 502

    # 3. Valid call succeeds and consumes the 1 allowed request.
    monkeypatch.setattr(
        "sm_ai.contracts.call",
        AsyncMock(return_value=AiCallResult(output="New climate policy summary.", model_name="f")),
    )
    r_ok = await authenticated_client.post(
        f"/api/news/articles/{full_id}/suggest-seo",
        json={"field": "excerpt"},
        headers=headers,
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["suggestion"] == "New climate policy summary."

    # 4. Next call exceeds quota -> 402 quota_exceeded.
    r_quota = await authenticated_client.post(
        f"/api/news/articles/{full_id}/suggest-seo",
        json={"field": "seo_title"},
        headers=headers,
    )
    assert r_quota.status_code == 402
    body = r_quota.json()
    assert body["detail"] == "quota_exceeded"
    assert body["meter"] == "ai.requests"
    assert body["limit"] == 1
    assert body["used"] == 1
