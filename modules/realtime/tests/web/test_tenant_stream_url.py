from sm_realtime.core.constants import STREAM_URL
from sm_realtime.web.shared_props import tenant_stream_url


def test_stream_url_changes_with_tenant_without_exposing_it():
    a, b = tenant_stream_url("acme"), tenant_stream_url("globex")
    assert a.startswith(f"{STREAM_URL}?t=")
    assert a != b
    assert tenant_stream_url("acme") == a
    assert "acme" not in a
