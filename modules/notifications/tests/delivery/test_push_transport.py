"""Tests for Web Push payload byte-cap enforcement and HTTP transport mapping."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import timedelta

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.core import constants
from sm_notifications.delivery import push_send
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.push_crypto import (
    b64u_encode,
    generate_vapid_keypair,
    load_vapid_private_key,
    public_key_b64u,
)
from sm_notifications.delivery.push_transport import (
    PushStatus,
    build_push_payload,
    send_push,
)
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Notification

from tests.delivery.test_push_delivery import _add_push_delivery, _make_sub, _vapid_runtime


def _note(title: str = "Hello", body: str | None = "Body", link: str | None = "/x") -> Notification:
    return Notification(user_id="u1", kind="demo.k", title=title, body=body, link=link)


def test_build_push_payload_resolves_relative_and_uppercase_absolute_links():
    rel = json.loads(build_push_payload(_note(link="/orders/1"), "https://app.example.com/"))
    assert rel["link"] == "https://app.example.com/orders/1"

    upper = json.loads(
        build_push_payload(_note(link="HTTPS://app.example.com/a"), "https://app.example.com")
    )
    assert upper["link"] == "HTTPS://app.example.com/a"


@pytest.mark.parametrize(
    ("title", "body", "link"),
    [
        ("Title", "A" * 5000, "/orders/1"),
        ("Title", None, "/" + ("漢" * 1800)),
        ("漢" * 1200, "B" * 2000, "/" + ("x" * 1500)),
    ],
)
def test_build_push_payload_always_fits_byte_budget(
    title: str, body: str | None, link: str | None
):
    payload = build_push_payload(_note(title=title, body=body, link=link), "https://app.example.com")
    assert len(payload) <= constants.PUSH_PAYLOAD_MAX_BYTES
    parsed = json.loads(payload)
    assert parsed["kind"] == "demo.k"


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (201, PushStatus.SENT),
        (404, PushStatus.GONE),
        (410, PushStatus.GONE),
        (429, PushStatus.TRANSIENT),
        (503, PushStatus.TRANSIENT),
        (400, PushStatus.REJECTED),
    ],
)
async def test_send_push_maps_http_statuses(status_code: int, expected: PushStatus):
    pub_b64, priv_b64 = generate_vapid_keypair()
    ua_private = ec.generate_private_key(ec.SECP256R1())
    p256dh = public_key_b64u(ua_private.public_key())
    auth = b64u_encode(os.urandom(16))

    async def _public_dns(_host: str, _port: int) -> list[str]:
        return ["142.250.185.10"]

    transport = httpx.MockTransport(lambda _req: httpx.Response(status_code))
    async with httpx.AsyncClient(transport=transport) as client:
        result = await send_push(
            endpoint="https://push.example.com/sub/1",
            p256dh=p256dh,
            auth=auth,
            payload=b'{"title":"Hi"}',
            vapid_private_key=load_vapid_private_key(priv_b64),
            vapid_public_key=pub_b64,
            vapid_subject="mailto:ops@example.com",
            client=client,
            resolver=_public_dns,
        )
    assert result is expected


async def test_send_push_handles_timeout_and_private_dns():
    pub_b64, priv_b64 = generate_vapid_keypair()
    ua_private = ec.generate_private_key(ec.SECP256R1())
    p256dh = public_key_b64u(ua_private.public_key())
    auth = b64u_encode(os.urandom(16))

    async def _private_dns(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1"]

    async def _public_dns(_host: str, _port: int) -> list[str]:
        return ["142.250.185.10"]

    def _raise_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_raise_timeout)) as client:
        rejected = await send_push(
            endpoint="https://push.example.com/sub/1",
            p256dh=p256dh,
            auth=auth,
            payload=b'{"title":"Hi"}',
            vapid_private_key=load_vapid_private_key(priv_b64),
            vapid_public_key=pub_b64,
            vapid_subject="mailto:ops@example.com",
            client=client,
            resolver=_private_dns,
        )
        timed_out = await send_push(
            endpoint="https://push.example.com/sub/1",
            p256dh=p256dh,
            auth=auth,
            payload=b'{"title":"Hi"}',
            vapid_private_key=load_vapid_private_key(priv_b64),
            vapid_public_key=pub_b64,
            vapid_subject="mailto:ops@example.com",
            client=client,
            resolver=_public_dns,
        )
    assert rejected is PushStatus.REJECTED
    assert timed_out is PushStatus.TIMEOUT


async def test_send_push_rejects_invalid_port_and_bounds_cumulative_timeout():
    pub_b64, priv_b64 = generate_vapid_keypair()
    ua_private = ec.generate_private_key(ec.SECP256R1())
    p256dh = public_key_b64u(ua_private.public_key())
    auth = b64u_encode(os.urandom(16))

    bad_port = await send_push(
        endpoint="https://142.250.185.10:99999/sub/1",
        p256dh=p256dh,
        auth=auth,
        payload=b'{"title":"Hi"}',
        vapid_private_key=load_vapid_private_key(priv_b64),
        vapid_public_key=pub_b64,
        vapid_subject="mailto:ops@example.com",
    )
    assert bad_port is PushStatus.REJECTED

    async def _slow_dns(_host: str, _port: int) -> list[str]:
        await asyncio.sleep(0.06)
        return ["142.250.185.10"]

    async def _slow_http(_req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.06)
        return httpx.Response(201)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_slow_http)) as client:
        res = await send_push(
            endpoint="https://push.example.com/sub/1",
            p256dh=p256dh,
            auth=auth,
            payload=b'{"title":"Hi"}',
            vapid_private_key=load_vapid_private_key(priv_b64),
            vapid_public_key=pub_b64,
            vapid_subject="mailto:ops@example.com",
            timeout=0.08,
            client=client,
            resolver=_slow_dns,
        )
    assert res is PushStatus.TIMEOUT


async def test_push_partial_success_marks_sent_and_deadline_bounds_fanout(db, monkeypatch):
    db.add(_make_sub("u1", "ok"))
    db.add(_make_sub("u1", "flaky"))
    db.add(_make_sub("u2", "slow-1"))
    db.add(_make_sub("u2", "slow-2"))
    await db.flush()

    now = utcnow()
    r_partial = await _add_push_delivery(db, "u1", at=now - timedelta(seconds=1))
    r_slow = await _add_push_delivery(db, "u2", at=now - timedelta(seconds=1))
    await db.commit()

    async def _fake_send(**kwargs):
        if kwargs["endpoint"].endswith("/ok"):
            return PushStatus.SENT
        return PushStatus.TRANSIENT

    monkeypatch.setattr(push_send, "_send_push", _fake_send)
    rt = _vapid_runtime({"u1": "u1@example.com", "u2": "u2@example.com"})
    claimed = await claim_batch(db, now)
    await db.commit()
    stats = await deliver_batch(rt, db, claimed, now=now)
    assert stats.sent == 1
    assert stats.retried == 1
    await db.refresh(r_partial)
    await db.refresh(r_slow)
    assert r_partial.status == constants.STATUS_SENT
    assert r_slow.status == constants.STATUS_PENDING
    assert r_slow.error_code == constants.ERR_SEND_FAILED

    ticks = iter([0.0, 0.0, 100.0])
    monkeypatch.setattr("sm_notifications.delivery.send._clock", lambda: next(ticks, 100.0))
    r_budget = await _add_push_delivery(db, "u2", at=now - timedelta(seconds=1))
    await db.commit()
    claimed2 = await claim_batch(db, now)
    await db.commit()
    budget_calls: list[str] = []

    async def _budget_send(**kwargs):
        budget_calls.append(kwargs["endpoint"])
        return PushStatus.TRANSIENT

    monkeypatch.setattr(push_send, "_send_push", _budget_send)
    stats2 = await deliver_batch(rt, db, claimed2, now=now, started=0.0, sweep_budget=10.0)
    assert stats2.retried == 1
    assert len(budget_calls) == 1
    await db.refresh(r_budget)
    assert r_budget.error_code == constants.ERR_SEND_TIMEOUT


async def test_push_allows_active_member_without_email_and_blocks_non_member(db, monkeypatch):
    db.add(_make_sub("u-no-email", "ne1"))
    db.add(_make_sub("u-former", "fm1"))
    await db.flush()
    now = utcnow()
    r_ok = await _add_push_delivery(db, "u-no-email", at=now - timedelta(seconds=1))
    r_no = await _add_push_delivery(db, "u-former", at=now - timedelta(seconds=1))
    await db.commit()

    async def _ok_send(**_kwargs):
        return PushStatus.SENT

    monkeypatch.setattr(push_send, "_send_push", _ok_send)
    rt = _vapid_runtime(
        {},
        skipped={
            "u-no-email": constants.ERR_NO_EMAIL,
            "u-former": constants.ERR_NOT_MEMBER,
        },
    )
    claimed = await claim_batch(db, now)
    await db.commit()
    stats = await deliver_batch(rt, db, claimed, now=now)
    assert stats.sent == 1
    assert stats.skipped == 1
    await db.refresh(r_ok)
    await db.refresh(r_no)
    assert r_ok.status == constants.STATUS_SENT
    assert r_no.error_code == constants.ERR_NOT_MEMBER
