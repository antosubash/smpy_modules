"""Edge-case transport tests: NUL stripping, bounded streaming, transient DNS, bad headers."""

from __future__ import annotations

import socket
from unittest.mock import patch

import httpx
from sm_webhooks.core import constants
from sm_webhooks.delivery.transport import send_webhook


async def _public_resolver(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


async def test_transport_nul_stripping_and_bounded_streaming():
    chunks_yielded = 0
    captured_accept_encoding = ""

    class _BoundedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal chunks_yielded
            chunks_yielded += 1
            yield b"ok\x00" + b"a" * 256
            chunks_yielded += 1
            yield b"b" * 300
            chunks_yielded += 1
            raise AssertionError("stream consumed past RESPONSE_SNIPPET_MAX_BYTES")

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_accept_encoding
        captured_accept_encoding = request.headers.get("accept-encoding", "")
        return httpx.Response(200, stream=_BoundedStream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        outcome = await send_webhook(
            url="https://hooks.example.com/ok",
            event_name="orders.created",
            event_id="evt-nul",
            payload={"ok": True},
            signing_secret="whsec_test",
            client=client,
            resolver=_public_resolver,
        )
        assert outcome.delivered is True
        assert captured_accept_encoding == "identity"
        assert chunks_yielded == 2
        assert outcome.response_snippet is not None
        assert "\x00" not in outcome.response_snippet
        assert len(outcome.response_snippet) <= constants.RESPONSE_SNIPPET_MAX_BYTES


async def test_transport_transient_dns_and_unicode_headers():
    with patch("socket.getaddrinfo", side_effect=socket.gaierror(socket.EAI_AGAIN, "try again")):
        outcome = await send_webhook(
            url="https://hooks.example.com/dns",
            event_name="orders.created",
            event_id="evt-dns",
            payload={"ok": True},
            signing_secret="whsec_test",
        )
        assert outcome.delivered is False
        assert outcome.retryable is True
        assert outcome.error_code == constants.ERR_DNS_TRANSIENT

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as client:
        outcome = await send_webhook(
            url="https://hooks.example.com/unicode",
            event_name="orders.übermittelt",
            event_id="evt-u",
            payload={"ok": True},
            signing_secret="whsec_test",
            client=client,
            resolver=_public_resolver,
        )
        assert outcome.delivered is False
        assert outcome.retryable is False
        assert outcome.error_code == constants.ERR_INVALID_HEADER
