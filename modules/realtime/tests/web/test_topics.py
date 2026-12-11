from types import SimpleNamespace

from fastapi import FastAPI, Request
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import get_app_services
from sm_realtime.web.topics import authorize_topics, parse_topics


def test_parse_topics_rejects_bad_and_caps_32():
    values = [
        "other-tenant/records.type:1",
        ":",
        "",
        "records:",
        "records:ü",
        "évents",
        "records:line\n",
        "r" * 65,
        "records:" + "x" * 129,
        "records",
        "records",
        "records:a:B_0-9.z",
    ]
    values.extend(f"records:{i}" for i in range(1000))
    assert parse_topics(values) == [
        ("records", None),
        ("records", "a:B_0-9.z"),
        *(("records", str(i)) for i in range(30)),
    ]


def test_parse_topics_accepts_maximum_channel_and_key_lengths():
    channel = "r" * 64
    key = "x" * 128

    assert parse_topics([f"{channel}:{key}"]) == [(channel, key)]


def _request(*permissions: str) -> Request:
    return Request(
        {
            "type": "http",
            "app": FastAPI(),
            "state": {
                "user": SimpleNamespace(id="u1", roles=()),
                "tenant_id": "t1",
                "resolved_permissions": set(permissions),
            },
        }
    )


async def test_permission_spec():
    specs = {"records": ChannelSpec("records", permission="records.view")}
    parsed = [("records", None)]
    assert await authorize_topics(_request(), specs, parsed) == ([], ["records"], [], False)
    for permission in ("records.view", "*"):
        assert await authorize_topics(_request(permission), specs, parsed) == (
            ["records"],
            [],
            [("records", None)],
            False,
        )


async def test_authorize_callable_and_exception_denies(caplog):
    request = _request("records.view")

    async def authorize(req, principal, key):
        assert req is request
        assert principal.user_id == "u1"
        assert principal.tenant_id == "t1"
        assert "records.view" in principal.permissions
        if key == "error":
            raise RuntimeError("policy failed")
        return key == "visible"

    specs = {"records": ChannelSpec("records", "records.view", authorize)}
    assert await authorize_topics(
        request, specs, parse_topics(["records:visible", "records:hidden", "records:error"])
    ) == (["records:visible"], ["records:hidden", "records:error"], [("records", "visible")], True)
    assert "policy failed" in caplog.text


def test_registration_uses_application_services():
    app = FastAPI()
    spec = ChannelSpec("records")
    register_channel(app, spec)
    assert get_app_services(app).channels == {"records": spec}
    assert get_app_services(FastAPI()).channels == {}
