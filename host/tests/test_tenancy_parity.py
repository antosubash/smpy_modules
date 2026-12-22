"""Every module's tenancy on the stacks ``create_app`` really builds (#125, #192).

The modules share the framework's ``ModuleTenancy``; this is the one place that sees all of
them on one host, so it pins that each is wired to it: the same mode as the framework's own
``tenancy_mode``, and the tenant the framework's middleware put on a request.
"""

from __future__ import annotations

from importlib import import_module

import pytest
from fastapi import Request
from httpx import ASGITransport, AsyncClient
from simple_module_hosting import Settings, create_app
from simple_module_hosting.pipeline.module_tenancy import tenant_header
from simple_module_hosting.pipeline.tenancy import tenancy_mode

_PACKAGES = (
    "news",
    "pagebuilder",
    "sm_ai",
    "sm_chat",
    "sm_events",
    "sm_images",
    "sm_newsletter",
    "sm_notifications",
    "sm_records",
    "sm_search",
    "sm_webhooks",
    "sm_workflows",
)
_TENANCY = {name: import_module(f"{name}.core.tenancy") for name in _PACKAGES}
_PUBLIC = {name: m for name, m in _TENANCY.items() if hasattr(m, "resolve_public")}

# Every row spells out all three settings, so a developer's .env cannot move it.
_SINGLE = {"multi_tenant": False, "tenant_header": ""}
_MULTI = {"multi_tenant": True, "default_tenant": ""}
_HOSTS = {
    "no TenantMiddleware": ({**_SINGLE, "default_tenant": ""}, "single", None),
    "fixed to default": ({**_SINGLE, "default_tenant": "default"}, "single", None),
    "multi, no header": ({**_MULTI, "tenant_header": ""}, "multi", None),
    "multi, header": ({**_MULTI, "tenant_header": "X-Tenant-ID"}, "multi", "X-Tenant-ID"),
}


@pytest.fixture(scope="module", params=list(_HOSTS))
def host(request):
    overrides, mode, header = _HOSTS[request.param]
    return create_app(Settings(**overrides)), mode, header


def test_every_module_reads_the_mode_the_framework_reports(host):
    app, mode, header = host
    assert str(tenancy_mode(app)) == mode
    assert {name: m.mode_of(app) for name, m in _TENANCY.items()} == dict.fromkeys(_TENANCY, mode)
    assert tenant_header(app) == header


def test_only_ai_and_chat_have_no_public_surface():
    assert set(_TENANCY) - set(_PUBLIC) == {"sm_ai", "sm_chat"}


async def test_the_resolvers_agree_on_a_real_request(host, monkeypatch):
    """One anonymous request through the stack ``create_app`` built (#192): every
    module's public resolver lands on the tenant the framework's own middleware
    put on the request — ``default`` on a single-tenant host, the header's
    tenant when one is configured, none otherwise.

    The tenants module's resolver is set aside so ``TenantMiddleware`` falls
    through to its header, which is what the ``multi, header`` row exercises."""
    app, mode, header = host
    monkeypatch.setattr(app.state, "tenant_resolver", None, raising=False)
    # Under /health/: the setup gate lets it through on a host with no admin yet.
    path = f"/health/_parity_probe_{mode}_{header or 'none'}"
    app.state.public_routes.add_exact(path)  # anonymous, as a visitor is

    @app.get(path)
    async def probe(request: Request) -> dict:
        return {name: module.resolve_public(request) for name, module in _PUBLIC.items()}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.get(path, headers={"X-Tenant-ID": "acme"})
    assert response.status_code == 200, response.text
    expected = "default" if mode == "single" else "acme" if header else None
    assert response.json() == dict.fromkeys(_PUBLIC, expected)
