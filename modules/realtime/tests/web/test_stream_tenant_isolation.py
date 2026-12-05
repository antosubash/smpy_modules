from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from simple_module_core.access.tenancy import TenancyMode
from sm_realtime.web.tenant import resolve_request_tenant


@pytest.mark.parametrize(
    ("source", "role", "expected"),
    [("subdomain", None, None), ("subdomain", "member", "tenant-a"), ("claim", None, "tenant-a")],
)
def test_tenant_resolution_rejects_public_host_binding_without_membership(source, role, expected):
    app = FastAPI()
    app.state.sm = SimpleNamespace(tenancy=TenancyMode.MULTI)
    request = Request(
        {
            "type": "http",
            "app": app,
            "state": {"tenant_id": "tenant-a", "tenant_source": source, "tenant_role": role},
        }
    )
    assert resolve_request_tenant(request) == expected
