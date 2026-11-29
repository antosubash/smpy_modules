"""The three tenancy-mode detectors agree, on stacks the framework really builds (#125).

pagebuilder, news and records each carry a copy of the detector — published
modules cannot import one another — and each reads framework internals
(``TenantMiddleware``'s ``fixed``/``header`` keywords off ``user_middleware``).
This is the one place that sees all three, so it pins two things: they give
the same answer, and that answer matches the framework's own public
``tenancy_mode`` for every way ``create_app`` installs the middleware. A
framework that renamed a keyword would make the copies fall back to MULTI
and fail the ``single`` rows here, rather than pass silently.
"""

from __future__ import annotations

import news.core.tenancy
import pagebuilder.core.tenancy
import pytest
import sm_events.core.tenancy
import sm_events.core.tenancy._mode
import sm_newsletter.core.tenancy
import sm_newsletter.core.tenancy._mode
import sm_records.core.tenancy
import sm_records.core.tenancy._mode
from fastapi import Request
from httpx import ASGITransport, AsyncClient
from simple_module_hosting import Settings, create_app

_DETECTORS = {
    "pagebuilder": pagebuilder.core.tenancy,
    "news": news.core.tenancy,
    "records": sm_records.core.tenancy._mode,
    "newsletter": sm_newsletter.core.tenancy._mode,
    "events": sm_events.core.tenancy._mode,
}
_RESOLVERS = {
    "pagebuilder": pagebuilder.core.tenancy,
    "news": news.core.tenancy,
    "records": sm_records.core.tenancy,
    "newsletter": sm_newsletter.core.tenancy,
    "events": sm_events.core.tenancy,
}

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


@pytest.mark.parametrize("name", list(_DETECTORS))
def test_each_detector_reads_the_built_stack(host, name):
    app, mode, _header = host
    detector = _DETECTORS[name]
    entry = detector._tenant_middleware(app)
    if entry is not None:
        assert detector._kwargs(entry) is not None, (
            f"{name}: the framework installs TenantMiddleware with arguments the "
            f"detector does not recognise: args={entry.args!r} kwargs={entry.kwargs!r}"
        )
    assert detector.detect_mode(app) == mode


def test_the_detectors_agree_with_each_other_and_the_framework(host):
    from simple_module_hosting.pipeline.tenancy import tenancy_mode

    app, mode, _header = host
    assert {name: d.detect_mode(app) for name, d in _DETECTORS.items()} == dict.fromkeys(
        _DETECTORS, mode
    )
    assert str(tenancy_mode(app)) == mode


def test_the_header_readers_agree(host):
    app, mode, header = host
    assert sm_records.core.tenancy._mode.tenant_header(app) == header
    expected = () if mode == "single" else ("Cookie", header) if header else ("Cookie",)
    # tenant_vary reads the stored mode, which needs on_startup; detect on the fly.
    for detector in (pagebuilder.core.tenancy, news.core.tenancy):
        assert detector.tenant_vary(app) == expected


def test_create_app_still_leaves_state_sm(host):
    """pagebuilder's and news' ``_framework_mode`` take the framework's SINGLE
    as an answer only on an app carrying ``state.sm`` (#192); without it a
    factory-built stack entry would turn every host MULTI."""
    app, _mode, _header = host
    assert getattr(app.state, "sm", None) is not None, "create_app no longer sets app.state.sm"
    for detector in (pagebuilder.core.tenancy, news.core.tenancy):
        assert detector._framework_mode(app) is not None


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
        return {name: module.resolve_public(request) for name, module in _RESOLVERS.items()}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.get(path, headers={"X-Tenant-ID": "acme"})
    assert response.status_code == 200, response.text
    expected = "default" if mode == "single" else "acme" if header else None
    assert response.json() == dict.fromkeys(_RESOLVERS, expected)
