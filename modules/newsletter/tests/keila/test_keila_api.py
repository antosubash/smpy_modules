"""HTTP API tests for Keila settings, API key, connection test, senders and segments."""

from __future__ import annotations

import httpx
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sm_newsletter.core import constants
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.web.endpoints import keila_api
from tests.support.app import build_app as _build

SETTINGS_URL = f"{constants.ROUTE_PREFIX_API}/settings"
KEILA_SETTINGS_URL = f"{SETTINGS_URL}/keila"
KEILA_KEY_URL = f"{SETTINGS_URL}/keila-api-key"
KEILA_TEST_URL = f"{SETTINGS_URL}/keila/test"
SENDERS_URL = f"{constants.ROUTE_PREFIX_API}/keila/senders"
SEGMENTS_URL = f"{constants.ROUTE_PREFIX_API}/keila/segments"

VIEW = {"x-perms": constants.PERM_VIEW}
MANAGE = {"x-perms": constants.PERM_MANAGE}
BOTH = {"x-perms": f"{constants.PERM_MANAGE},{constants.PERM_SETTINGS_EDIT}"}


@pytest_asyncio.fixture
async def built():
    app, state = await _build()
    yield app, state
    await state.engine.dispose()


@pytest_asyncio.fixture
async def client(built):
    app, _ = built
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def test_keila_settings_permissions_and_crud(client) -> None:
    assert (await client.get(KEILA_SETTINGS_URL, headers=VIEW)).status_code == 403
    put_unauth = await client.put(KEILA_SETTINGS_URL, json={"enabled": True}, headers=MANAGE)
    assert put_unauth.status_code == 403
    key_unauth = await client.put(KEILA_KEY_URL, json={"api_key": "k"}, headers=MANAGE)
    assert key_unauth.status_code == 403

    res = await client.get(KEILA_SETTINGS_URL, headers=MANAGE)
    assert res.status_code == 200
    assert res.json() == {
        "enabled": False,
        "base_url": "",
        "effective_base_url": "",
        "has_api_key": False,
        "sender_id": "",
    }

    res = await client.put(
        KEILA_SETTINGS_URL,
        json={"enabled": True, "base_url": "https://keila.org/", "sender_id": "ms_1"},
        headers=BOTH,
    )
    assert res.status_code == 200, res.text
    assert res.json() == {
        "enabled": True,
        "base_url": "https://keila.org",
        "effective_base_url": "https://keila.org",
        "has_api_key": False,
        "sender_id": "ms_1",
        "api_key_cleared": False,
    }


async def test_api_key_never_echoed_and_cleared_on_url_change(client) -> None:
    bad = await client.put(KEILA_KEY_URL, json={"api_key": "   "}, headers=BOTH)
    assert bad.status_code == 422

    bad_type = await client.put(KEILA_KEY_URL, json={"wrong": "super-secret-value"}, headers=BOTH)
    assert bad_type.status_code == 422
    assert "super-secret-value" not in bad_type.text

    res = await client.put(KEILA_KEY_URL, json={"api_key": "keila-secret-token"}, headers=BOTH)
    assert res.status_code == 200
    assert res.json() == {"has_api_key": True}
    assert "keila-secret-token" not in res.text

    moved = await client.put(
        KEILA_SETTINGS_URL, json={"base_url": "https://other.keila.org"}, headers=BOTH
    )
    assert moved.status_code == 200
    assert moved.json()["api_key_cleared"] is True
    assert moved.json()["has_api_key"] is False


async def test_changing_system_default_url_clears_inheriting_api_key(client) -> None:
    res = await client.put(
        SETTINGS_URL, json={"keila_default_base_url": "https://shared1.keila.org/"}, headers=BOTH
    )
    assert res.status_code == 200
    assert res.json()["keila_default_base_url"] == "https://shared1.keila.org"

    await client.put(KEILA_KEY_URL, json={"api_key": "shared-key"}, headers=BOTH)
    cur = (await client.get(KEILA_SETTINGS_URL, headers=MANAGE)).json()
    assert cur["effective_base_url"] == "https://shared1.keila.org"
    assert cur["has_api_key"] is True

    res2 = await client.put(
        SETTINGS_URL, json={"keila_default_base_url": "https://shared2.keila.org"}, headers=BOTH
    )
    assert res2.status_code == 200
    after = (await client.get(KEILA_SETTINGS_URL, headers=MANAGE)).json()
    assert after["effective_base_url"] == "https://shared2.keila.org"
    assert after["has_api_key"] is False


async def test_keila_test_senders_and_segments(client, monkeypatch) -> None:
    # Unconfigured
    t0 = await client.post(KEILA_TEST_URL, headers=MANAGE)
    assert t0.status_code == 200
    assert t0.json() == {"ok": False, "senders": [], "error_code": "keila_not_configured"}
    assert (await client.get(SENDERS_URL, headers=MANAGE)).status_code == 409
    assert (await client.get(SEGMENTS_URL, headers=VIEW)).status_code == 409

    await client.put(
        KEILA_SETTINGS_URL,
        json={"enabled": True, "base_url": "https://keila.test"},
        headers=BOTH,
    )
    await client.put(KEILA_KEY_URL, json={"api_key": "live-key"}, headers=BOTH)

    mode = {"status": 200}

    def handler(req: httpx.Request) -> httpx.Response:
        if mode["status"] != 200:
            return httpx.Response(mode["status"], json={"errors": [{"title": "Err"}]})
        if req.url.path == "/api/v1/senders":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "ms_1",
                            "name": "Primary",
                            "from_email": "news@example.org",
                            "from_name": "News",
                        }
                    ]
                },
            )
        if req.url.path == "/api/v1/segments":
            return httpx.Response(
                200, json={"data": [{"id": "seg_1", "name": "All EU", "filter": None}]}
            )
        raise AssertionError(f"Unexpected {req.url}")

    real_cls = KeilaClient
    monkeypatch.setattr(
        keila_api,
        "KeilaClient",
        lambda url, key: real_cls(url, key, transport=httpx.MockTransport(handler)),
    )

    t_ok = await client.post(KEILA_TEST_URL, headers=MANAGE)
    assert t_ok.status_code == 200
    assert t_ok.json()["ok"] is True
    assert t_ok.json()["error_code"] is None
    assert len(t_ok.json()["senders"]) == 1

    senders = await client.get(SENDERS_URL, headers=MANAGE)
    assert senders.status_code == 200
    assert senders.json()["items"][0]["id"] == "ms_1"

    segments = await client.get(SEGMENTS_URL, headers=VIEW)
    assert segments.status_code == 200
    assert segments.json() == {"items": [{"id": "seg_1", "name": "All EU", "filter": None}]}

    mode["status"] = 403
    t_auth = await client.post(KEILA_TEST_URL, headers=MANAGE)
    assert t_auth.json() == {"ok": False, "senders": [], "error_code": "keila_auth_failed"}

    mode["status"] = 503
    t_down = await client.post(KEILA_TEST_URL, headers=MANAGE)
    assert t_down.json() == {"ok": False, "senders": [], "error_code": "keila_unavailable"}
