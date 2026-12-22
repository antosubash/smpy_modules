"""Tenancy core: mode detection, the startup refusal, request binding.

Route-level and isolation coverage arrives with the models and routers.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from news.core import tenancy
from news.core.tenancy import DEFAULT_TENANT, TenancyMode
from simple_module_db import current_tenant_id, tenant_context
from simple_module_hosting.pipeline.middleware import TenantMiddleware


def _app(**tenant_kwargs) -> FastAPI:
    app = FastAPI()
    app.add_middleware(TenantMiddleware, **tenant_kwargs)
    return app


def test_no_middleware_is_single():
    assert tenancy.detect_mode(FastAPI()) is TenancyMode.SINGLE


def test_fixed_default_is_single():
    assert tenancy.detect_mode(_app(fixed=DEFAULT_TENANT)) is TenancyMode.SINGLE


def test_resolving_middleware_is_multi():
    assert tenancy.detect_mode(_app(header="X-Tenant-ID")) is TenancyMode.MULTI
    assert tenancy.detect_mode(_app()) is TenancyMode.MULTI


def test_configure_refuses_a_host_pinned_elsewhere():
    with pytest.raises(RuntimeError, match=r"TenantMiddleware\(fixed='acme'\)"):
        tenancy.configure(_app(fixed="acme"))


def test_configure_stores_the_mode_on_news_state():
    app = _app()
    app.state.news = SimpleNamespace()
    assert tenancy.configure(app) is TenancyMode.MULTI
    assert app.state.news.tenancy is TenancyMode.MULTI
    assert tenancy.mode_of(app) is TenancyMode.MULTI


def test_configure_without_news_state_still_remembers_the_mode():
    app = _app()
    assert tenancy.configure(app) is TenancyMode.MULTI
    assert tenancy.mode_of(app) is TenancyMode.MULTI


def _request(app: FastAPI, tenant: object = None) -> SimpleNamespace:
    return SimpleNamespace(app=app, state=SimpleNamespace(tenant_id=tenant))


def test_single_mode_resolves_default_without_an_upstream_tenant():
    app = FastAPI()
    assert tenancy.resolve_admin(_request(app, None)) == DEFAULT_TENANT
    assert tenancy.resolve_public(_request(app, None)) == DEFAULT_TENANT


def test_an_upstream_tenant_wins_over_single_mode():
    """The mode only fills a gap (#192): a wrong SINGLE fails closed."""
    app = FastAPI()
    assert tenancy.resolve_admin(_request(app, "acme")) == "acme"
    assert tenancy.resolve_public(_request(app, "acme")) == "acme"
    with tenant_context("beta"):
        assert tenancy.resolve_admin(_request(app, None)) == "beta"


def test_multi_mode_uses_the_resolved_tenant():
    app = _app()
    assert tenancy.resolve_admin(_request(app, "acme")) == "acme"
    assert tenancy.resolve_public(_request(app, "acme")) == "acme"


@pytest.mark.unbound_tenant
@pytest.mark.parametrize("value", [None, "", "x" * 51, "../etc"])
def test_multi_mode_without_a_tenant(value):
    app = _app()
    assert tenancy.resolve_public(_request(app, value)) is None
    with pytest.raises(HTTPException) as caught:
        tenancy.resolve_admin(_request(app, value))
    assert caught.value.status_code == 403
    assert caught.value.detail == "tenant_required"


@pytest.mark.unbound_tenant
async def test_bind_public_binds_for_the_request_and_unbinds():
    dep = tenancy.bind_public(_request(_app(), "acme"))
    assert await dep.__anext__() == "acme"
    assert current_tenant_id.get() == "acme"
    with pytest.raises(StopAsyncIteration):
        await dep.__anext__()
    assert current_tenant_id.get() is None


@pytest.mark.unbound_tenant
async def test_bind_public_404s_without_a_tenant():
    dep = tenancy.bind_public(_request(_app(), None))
    with pytest.raises(HTTPException) as caught:
        await dep.__anext__()
    assert caught.value.status_code == 404
    assert caught.value.detail == "Article not found"


@pytest.mark.unbound_tenant
async def test_bind_admin_binds_the_default_in_single_mode():
    dep = tenancy.bind_admin(_request(FastAPI(), None))
    assert await dep.__anext__() == DEFAULT_TENANT
    assert current_tenant_id.get() == DEFAULT_TENANT
    with pytest.raises(StopAsyncIteration):
        await dep.__anext__()


@pytest.mark.unbound_tenant
def test_search_tenant_refuses_when_nothing_is_bound():
    """No fallback to the default (#210): unbound, it cannot tell the mode."""
    with pytest.raises(HTTPException) as refused:
        tenancy.search_tenant()
    assert (refused.value.status_code, refused.value.detail) == (403, tenancy.TENANT_REQUIRED)
    with tenant_context("acme"):
        assert tenancy.search_tenant() == "acme"


def test_request_vary_is_empty_on_a_single_tenant_host():
    assert tenancy.request_vary(_request(FastAPI())) == ()
    assert tenancy.request_vary(_request(_app(fixed=DEFAULT_TENANT))) == ()


def test_request_vary_names_cookie_and_the_configured_header():
    assert tenancy.request_vary(_request(_app())) == ("Cookie",)
    assert tenancy.request_vary(_request(_app(header="X-Tenant-ID"))) == (
        "Cookie",
        "X-Tenant-ID",
    )


def _with_base_url(app: FastAPI, url: str) -> FastAPI:
    app.state.news = SimpleNamespace(settings=SimpleNamespace(public_base_url=url))
    return app


def test_configure_warns_about_a_host_wide_base_url_in_multi_mode(caplog):
    with caplog.at_level("WARNING", logger="simple_module.news"):
        tenancy.configure(_with_base_url(_app(), "https://a.example"))
    assert "public_base_url" in caplog.text


@pytest.mark.parametrize(("multi", "url"), [(False, "https://a.example"), (True, "")])
def test_configure_is_quiet_about_the_base_url_otherwise(caplog, multi, url):
    app = _with_base_url(_app() if multi else FastAPI(), url)
    with caplog.at_level("WARNING", logger="simple_module.news"):
        tenancy.configure(app)
    assert "public_base_url" not in caplog.text
