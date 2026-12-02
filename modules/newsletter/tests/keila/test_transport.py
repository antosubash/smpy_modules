"""Unit tests for KeilaTransport and its integration with classify()."""

from __future__ import annotations

import json

import httpx
import pytest
from sm_newsletter.core.errors import KeilaNotConfigured
from sm_newsletter.keila.config import ResolvedKeilaConfig
from sm_newsletter.sending.classify import classify
from sm_newsletter.sending.transport.keila import KEILA_CONTACT_ID_HEADER, KeilaTransport
from sm_newsletter.sending.transport.message import OutgoingMessage


def _msg(*, headers: dict[str, str] | None = None) -> OutgoingMessage:
    return OutgoingMessage(
        sender="News <news@example.org>",
        to="Ada <ada@example.org>",
        subject="Issue #1",
        html="<p>Hello</p>",
        text="Hello",
        reply_to="reply@example.org",
        headers=headers or {},
        ref="campaign=1 send=1",
    )


def test_transport_metadata_and_from_config() -> None:
    t = KeilaTransport("https://keila.test", "super-secret-keila-key", "ms_1")
    assert t.name == "keila"
    assert t.supports_list_unsubscribe is False
    assert "super-secret-keila-key" not in repr(t)

    incomplete = ResolvedKeilaConfig(
        enabled=True,
        base_url="",
        effective_base_url="",
        api_key="k",
        has_api_key=True,
        sender_id="ms_1",
    )
    with pytest.raises(KeilaNotConfigured):
        KeilaTransport.from_config(incomplete)


async def test_send_accepted_and_contact_id_header() -> None:
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"data": {"id": "m_1"}})

    transport = KeilaTransport(
        "https://keila.test", "k", "ms_1", http_transport=httpx.MockTransport(handler)
    )
    async with transport.session() as sess:
        r1 = await sess.send(_msg())
        r2 = await sess.send(_msg(headers={KEILA_CONTACT_ID_HEADER: "c_42"}))

    assert r1.outcome == "accepted" and r1.code == 200
    assert classify(r1).action == "sent"
    assert seen[0]["data"]["recipient_email"] == "ada@example.org"
    assert "reply_to" not in seen[0]["data"] and "headers" not in seen[0]["data"]

    assert r2.outcome == "accepted" and r2.code == 200
    assert seen[1]["data"]["contact_id"] == "c_42"
    assert "recipient_email" not in seen[1]["data"]


@pytest.mark.parametrize(
    ("status", "expected_outcome", "expected_action", "expected_stop"),
    [
        (401, "failed", "pause", True),
        (403, "failed", "pause", True),
        (429, "failed", "retry", True),
        (500, "failed", "retry", True),
        (503, "failed", "retry", True),
    ],
)
async def test_send_retryable_and_auth_failures(
    status: int, expected_outcome: str, expected_action: str, expected_stop: bool
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"errors": [{"status": str(status), "title": "Fail"}]})

    transport = KeilaTransport(
        "https://keila.test", "k", "ms_1", http_transport=httpx.MockTransport(handler)
    )
    async with transport.session() as sess:
        res = await sess.send(_msg())

    assert res.outcome == expected_outcome
    verdict = classify(res)
    assert verdict.action == expected_action
    assert verdict.stop_tick is expected_stop


@pytest.mark.parametrize("status", [400, 402, 422])
async def test_send_client_rejections(status: int) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"errors": [{"status": str(status), "title": "Bad"}]})

    transport = KeilaTransport(
        "https://keila.test", "k", "ms_1", http_transport=httpx.MockTransport(handler)
    )
    async with transport.session() as sess:
        res = await sess.send(_msg())

    assert res.outcome == "rejected"
    assert res.code == status


async def test_send_connect_error_and_read_timeout() -> None:
    def connect_fail(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    def read_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    t1 = KeilaTransport(
        "https://keila.test", "k", "ms_1", http_transport=httpx.MockTransport(connect_fail)
    )
    async with t1.session() as sess:
        r1 = await sess.send(_msg())
    assert r1.outcome == "failed" and r1.stage == "connect"
    assert classify(r1).action == "retry" and classify(r1).stop_tick is True

    t2 = KeilaTransport(
        "https://keila.test", "k", "ms_1", http_transport=httpx.MockTransport(read_timeout)
    )
    async with t2.session() as sess:
        r2 = await sess.send(_msg())
    assert r2.outcome == "unknown" and r2.stage == "data"
    assert classify(r2).action == "unknown"
