"""How pagebuilder reads the host's tenancy through ``ModuleTenancy`` (#125, #211, #212)."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from pagebuilder.core import tenancy
from pagebuilder.core.tenancy import TenancyMode

# --- fail-safe ----------------------------------------------------------------


def _with_entry(**fields):
    """A FastAPI app whose one stack entry is shaped by *fields*."""
    from simple_module_hosting.pipeline.middleware import TenantMiddleware

    app = FastAPI()
    app.user_middleware = [SimpleNamespace(cls=TenantMiddleware, **fields)]
    return app


@pytest.mark.parametrize(
    "fields",
    [
        {"args": (), "kwargs": {"pinned": "default"}},  # ``fixed`` renamed
        {"args": ("default",), "kwargs": {}},  # passed positionally
        {"args": ()},  # entries lost .kwargs
    ],
)
def test_unrecognised_arguments_are_multi_not_single(fields, caplog):
    app = _with_entry(**fields)
    app.state.pagebuilder = SimpleNamespace()
    assert tenancy.detect_mode(app) is TenancyMode.MULTI
    with caplog.at_level(logging.WARNING, logger="pagebuilder.tenancy"):
        assert tenancy.configure(app) is TenancyMode.MULTI
    assert "does not recognise" in caplog.text


def test_a_subclassed_middleware_is_still_found():
    from simple_module_hosting.pipeline.middleware import TenantMiddleware

    class Wrapped(TenantMiddleware):
        pass

    app = FastAPI()
    app.add_middleware(Wrapped)
    assert tenancy.detect_mode(app) is TenancyMode.MULTI


def test_an_unreadable_stack_refuses_to_guess():
    app = FastAPI()
    app.user_middleware = [object()]  # entries without .cls
    with pytest.raises(RuntimeError, match="Refusing to guess"):
        tenancy.configure(app)


def test_the_frameworks_own_multi_wins():
    app = FastAPI()  # no TenantMiddleware at all
    app.state.sm = SimpleNamespace(tenancy="multi")
    assert tenancy.detect_mode(app) is TenancyMode.MULTI


def _create_app_host(default_tenant_id):
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        tenancy="single", db=SimpleNamespace(default_tenant_id=default_tenant_id)
    )
    app.state.pagebuilder = SimpleNamespace()
    return app


def test_a_create_app_hosts_pinned_tenant_is_the_frameworks_answer():
    """``single_tenant_id``, not the stack: no ``TenantMiddleware`` here."""
    assert tenancy.configure(_create_app_host(None)) is TenancyMode.SINGLE
    with pytest.raises(RuntimeError, match="default_tenant='acme'"):
        tenancy.configure(_create_app_host("acme"))


def test_an_explicit_fixed_pin_must_agree_with_the_frameworks_answer():
    """``single_tenant_id`` says ``"default"`` but the stack pins ``"acme"``:
    requests would follow the middleware and background work the framework,
    so startup refuses the split (#212)."""
    from simple_module_hosting.pipeline.middleware import TenantMiddleware

    split = _create_app_host(None)
    split.add_middleware(TenantMiddleware, fixed="acme")
    with pytest.raises(RuntimeError, match=r"TenantMiddleware\(fixed='acme'\)") as refused:
        tenancy.configure(split)
    assert "default_tenant=" not in str(refused.value)  # the framework's pin is fine
    agreeing = _create_app_host(None)
    agreeing.add_middleware(TenantMiddleware, fixed="default")
    assert tenancy.configure(agreeing) is TenancyMode.SINGLE


def test_the_recorded_vary_headers_come_from_the_framework():
    from simple_module_hosting.pipeline.middleware import TenantMiddleware

    app = FastAPI()
    app.add_middleware(TenantMiddleware, header="X-Tenant-ID")
    state = SimpleNamespace(tenant_id="acme", tenant_vary=("Host",))
    request = SimpleNamespace(app=app, state=state, scope={})
    assert tenancy.request_vary(request) == ("Cookie", "X-Tenant-ID", "Host")


# --- no shared or premature cache ---------------------------------------------


def test_each_app_keeps_its_own_mode():
    """The mode lives on the app it was read from — nothing module-level."""
    from simple_module_hosting.pipeline.middleware import TenantMiddleware

    single, multi = FastAPI(), FastAPI()
    multi.add_middleware(TenantMiddleware, header="X-Tenant-ID")
    single.state.pagebuilder = SimpleNamespace()
    multi.state.pagebuilder = SimpleNamespace()
    assert tenancy.configure(single) is TenancyMode.SINGLE
    assert tenancy.configure(multi) is TenancyMode.MULTI
    assert tenancy.mode_of(single) is TenancyMode.SINGLE
    assert tenancy.mode_of(multi) is TenancyMode.MULTI


def test_a_detection_before_the_middleware_is_added_does_not_stick():
    from simple_module_hosting.pipeline.middleware import TenantMiddleware

    app = FastAPI()
    assert tenancy.mode_of(app) is TenancyMode.SINGLE  # nothing stored by this
    app.add_middleware(TenantMiddleware)
    assert tenancy.mode_of(app) is TenancyMode.MULTI
