"""Tests for SSRF URL/DNS/connect-time protection and HMAC-SHA256 signing."""

from __future__ import annotations

import httpx
import pytest
from sm_webhooks.core import constants
from sm_webhooks.delivery.signing import sign_payload, verify_signature
from sm_webhooks.delivery.transport import PinnedWebhookTransport, send_webhook
from sm_webhooks.delivery.url_safety import (
    UnsafeURLError,
    resolve_webhook_target,
    validate_webhook_url,
)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://hooks.example.com/events",
        "http://localhost:8080/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/hook",
        "https://[::ffff:127.0.0.1]/hook",
        "https://[::ffff:169.254.169.254]/hook",
        "https://user:pass@hooks.example.com/hook",
        "ftp://hooks.example.com/hook",
    ],
)
def test_validate_webhook_url_blocks_unsafe_targets(bad_url: str):
    with pytest.raises(UnsafeURLError):
        validate_webhook_url(bad_url)


def test_validate_webhook_url_allows_https_and_optional_localhost():
    cleaned, host, port = validate_webhook_url("https://hooks.example.com/v1")
    assert cleaned == "https://hooks.example.com/v1"
    assert host == "hooks.example.com"
    assert port == 443

    _, local_host, local_port = validate_webhook_url(
        "http://localhost:9000/hook", allow_http_localhost=True
    )
    assert local_host == "localhost"
    assert local_port == 9000


async def test_resolve_webhook_target_rejects_private_dns_resolution():
    async def private_resolver(_host: str, _port: int) -> list[str]:
        return ["10.0.0.42"]

    with pytest.raises(UnsafeURLError) as exc:
        await resolve_webhook_target("https://rebind.example.com/hook", resolver=private_resolver)
    assert exc.value.code == "non_public_address"


async def test_pinned_transport_connects_to_resolved_ip_with_sni():
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url.host),
                request.headers.get("host"),
                request.extensions.get("sni_hostname"),
            )
        )
        return httpx.Response(200, text="ok")

    async def public_resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    transport = PinnedWebhookTransport(
        resolver=public_resolver,
        inner=lambda: httpx.MockTransport(handler),
    )
    async with httpx.AsyncClient(transport=transport) as client:
        res = await client.post("https://hooks.example.com/events", content=b"{}")
    assert res.status_code == 200
    assert seen == [("93.184.216.34", "hooks.example.com", "hooks.example.com")]


async def test_send_webhook_blocks_redirects_and_signs_headers():
    captured_headers: dict[str, str] = {}
    captured_body = b""

    def ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_body
        captured_headers.update(dict(request.headers))
        captured_body = request.content
        return httpx.Response(200, text="accepted")

    async def public_resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        outcome = await send_webhook(
            url="https://hooks.example.com/events",
            event_name="orders.created",
            event_id="evt-123",
            payload={"order_id": "42"},
            signing_secret="whsec_current",
            previous_signing_secret="whsec_old",
            resolver=public_resolver,
            client=client,
            timestamp=1700000000,
        )
    assert outcome.delivered is True
    assert outcome.http_status == 200
    assert captured_headers[constants.HEADER_EVENT.lower()] == "orders.created"
    assert captured_headers[constants.HEADER_EVENT_ID.lower()] == "evt-123"
    sig = captured_headers[constants.HEADER_SIGNATURE.lower()]
    assert verify_signature(captured_body, sig, "whsec_current", now=1700000010)
    assert verify_signature(captured_body, sig, "whsec_old", now=1700000010)
    assert not verify_signature(captured_body, sig, "whsec_wrong", now=1700000010)

    def redirect_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(redirect_handler)) as client:
        redirect_outcome = await send_webhook(
            url="https://hooks.example.com/events",
            event_name="orders.created",
            event_id="evt-124",
            payload={"order_id": "43"},
            signing_secret="whsec_current",
            resolver=public_resolver,
            client=client,
        )
    assert redirect_outcome.delivered is False
    assert redirect_outcome.error_code == constants.ERR_REDIRECT
    assert redirect_outcome.retryable is False


def test_signature_replay_window():
    body = b'{"hello":"world"}'
    header = sign_payload(body, "whsec_test", timestamp=1000)
    assert verify_signature(body, header, "whsec_test", tolerance_seconds=300, now=1200)
    assert not verify_signature(body, header, "whsec_test", tolerance_seconds=300, now=1500)
