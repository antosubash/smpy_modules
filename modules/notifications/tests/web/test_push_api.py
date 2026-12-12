"""Tests for ``/api/notifications/push/...`` subscription & config endpoints."""

from __future__ import annotations

import os

from cryptography.hazmat.primitives.asymmetric import ec
from sm_notifications.core import constants, settings
from sm_notifications.delivery.push_crypto import (
    b64u_encode,
    generate_vapid_keypair,
    public_key_b64u,
)

from tests.web.support import as_user

CONFIG_URL = "/api/notifications/push/config"
SUBS_URL = "/api/notifications/push/subscriptions"
A = as_user("user-a")
B = as_user("user-b")


def _sub_payload(suffix: str = "1") -> dict:
    key = ec.generate_private_key(ec.SECP256R1())
    return {
        "endpoint": f"https://push.example.com/send/{suffix}",
        "keys": {
            "p256dh": public_key_b64u(key.public_key()),
            "auth": b64u_encode(os.urandom(16)),
        },
    }


async def test_config_reflects_vapid_settings_and_never_exposes_private_key(client):
    res = await client.get(CONFIG_URL, headers=A)
    assert res.status_code == 200
    assert res.json() == {
        "push_available": False,
        "vapid_public_key": "",
        "subscriptions_count": 0,
    }

    pub, priv = generate_vapid_keypair()
    settings.install(
        settings.NotificationsServices(
            settings=settings.NotificationsSettings(
                push_enabled=True,
                vapid_public_key=pub,
                vapid_private_key=priv,
                vapid_subject="mailto:admin@example.com",
            )
        )
    )
    res = await client.get(CONFIG_URL, headers=A)
    assert res.status_code == 200
    body = res.json()
    assert body["push_available"] is True
    assert body["vapid_public_key"] == pub
    assert priv not in str(body)


async def test_subscribe_upsert_list_and_unsubscribe(client):
    payload = _sub_payload("dev1")
    created = await client.post(
        SUBS_URL, json=payload, headers={**A, "User-Agent": "TestBrowser/1"}
    )
    assert created.status_code == 201
    sub_id = created.json()["id"]
    assert created.json()["endpoint"] == payload["endpoint"]

    # Re-subscribing the same endpoint upserts without creating a duplicate.
    updated_payload = {**payload, "keys": _sub_payload("dev1")["keys"]}
    again = await client.post(
        SUBS_URL, json=updated_payload, headers={**A, "User-Agent": "TestBrowser/1"}
    )
    assert again.status_code == 201
    assert again.json()["id"] == sub_id

    listed = await client.get(SUBS_URL, headers=A)
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1
    assert items[0]["user_agent"] == "TestBrowser/1"
    assert "p256dh" not in items[0]
    assert "auth" not in items[0]

    deleted = await client.request(
        "DELETE", SUBS_URL, json={"endpoint": payload["endpoint"]}, headers=A
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"removed": True}
    assert (await client.get(SUBS_URL, headers=A)).json()["items"] == []


async def test_delete_by_id_and_user_isolation(client):
    created = await client.post(SUBS_URL, json=_sub_payload("iso"), headers=A)
    sub_id = created.json()["id"]

    # User B cannot see or delete User A's subscription.
    assert (await client.get(SUBS_URL, headers=B)).json()["items"] == []
    assert (await client.delete(f"{SUBS_URL}/{sub_id}", headers=B)).status_code == 404

    # User A can delete their own subscription by ID.
    assert (await client.delete(f"{SUBS_URL}/{sub_id}", headers=A)).status_code == 200
    assert (await client.delete(f"{SUBS_URL}/{sub_id}", headers=A)).status_code == 404


async def test_invalid_endpoint_and_keys_return_422(client):
    bad_endpoint = {**_sub_payload("x"), "endpoint": "http://127.0.0.1/push"}
    assert (await client.post(SUBS_URL, json=bad_endpoint, headers=A)).status_code == 422

    bad_p256dh = _sub_payload("y")
    bad_p256dh["keys"]["p256dh"] = b64u_encode(b"short")
    assert (await client.post(SUBS_URL, json=bad_p256dh, headers=A)).status_code == 422

    bad_auth = _sub_payload("z")
    bad_auth["keys"]["auth"] = b64u_encode(b"too-short")
    assert (await client.post(SUBS_URL, json=bad_auth, headers=A)).status_code == 422


async def test_per_user_device_cap_returns_409(client):
    for i in range(constants.MAX_PUSH_SUBSCRIPTIONS_PER_USER):
        res = await client.post(SUBS_URL, json=_sub_payload(f"cap-{i}"), headers=A)
        assert res.status_code == 201
    overflow = await client.post(SUBS_URL, json=_sub_payload("cap-overflow"), headers=A)
    assert overflow.status_code == 409


async def test_auth_and_csrf_enforced(csrf_client):
    assert (await csrf_client.get(CONFIG_URL)).status_code == 401
    assert (await csrf_client.get(CONFIG_URL, headers=as_user("u1", token=True))).status_code == 403
    assert (await csrf_client.post(SUBS_URL, json=_sub_payload("c1"), headers=A)).status_code == 403

    token = (await csrf_client.get("/token")).json()["token"]
    res = await csrf_client.post(
        SUBS_URL, json=_sub_payload("c1"), headers={**A, "X-CSRF-Token": token}
    )
    assert res.status_code == 201


async def test_service_worker_endpoint_and_field_length_boundaries(client):
    sw = await client.get(constants.PUSH_SW_URL)
    assert sw.status_code == 200
    assert "javascript" in sw.headers["content-type"]
    assert sw.headers["service-worker-allowed"] == "/"
    assert "showNotification" in sw.text

    over_ep = {**_sub_payload("ep"), "endpoint": "https://push.example.com/" + ("a" * 2048)}
    assert (await client.post(SUBS_URL, json=over_ep, headers=A)).status_code == 422

    over_key = _sub_payload("k")
    over_key["keys"]["p256dh"] = "A" * (constants.PUSH_KEY_LEN + 1)
    assert (await client.post(SUBS_URL, json=over_key, headers=A)).status_code == 422

    over_ua = {**_sub_payload("ua"), "user_agent": "x" * (constants.PUSH_UA_LEN + 1)}
    assert (await client.post(SUBS_URL, json=over_ua, headers=A)).status_code == 422
