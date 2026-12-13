"""IP-pinned, SSRF-guarded HTTP transport for outbound webhook delivery."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from sm_webhooks.core import constants
from sm_webhooks.delivery.netsafe import harden
from sm_webhooks.delivery.signing import sign_payload
from sm_webhooks.delivery.url_safety import (
    Resolver,
    TransientDNSResolutionError,
    UnsafeURLError,
    resolve_webhook_target,
)

MAX_ADDRESSES_PER_ATTEMPT = 4


@dataclass(frozen=True)
class SendOutcome:
    delivered: bool
    http_status: int | None = None
    error_code: str | None = None
    response_snippet: str | None = None
    retryable: bool = False


def _inner_transport() -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport(verify=True, trust_env=False)


class PinnedWebhookTransport(httpx.AsyncBaseTransport):
    """Resolve and validate the target host at connect time and pin the request to its IP."""

    def __init__(
        self,
        *,
        allow_http_localhost: bool = False,
        resolver: Resolver | None = None,
        inner: Callable[[], httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        self._allow_http_localhost = allow_http_localhost
        self._resolver = resolver
        self._factory = inner or _inner_transport
        self._inners: dict[tuple[str, str, int | None], httpx.AsyncBaseTransport] = {}

    def _inner_for(self, url: httpx.URL) -> httpx.AsyncBaseTransport:
        origin = (url.scheme, url.host, url.port)
        if origin not in self._inners:
            self._inners[origin] = harden(self._factory())
        return self._inners[origin]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host, ips = await resolve_webhook_target(
            str(request.url),
            allow_http_localhost=self._allow_http_localhost,
            resolver=self._resolver,
        )
        inner = self._inner_for(request.url)
        extensions = dict(request.extensions)
        if request.url.scheme == "https":
            extensions["sni_hostname"] = host
        last_error: httpx.TransportError | None = None
        for ip in ips[:MAX_ADDRESSES_PER_ATTEMPT]:
            pinned = httpx.Request(
                method=request.method,
                url=request.url.copy_with(host=ip),
                headers=request.headers,
                stream=request.stream,
                extensions=extensions,
            )
            try:
                return await inner.handle_async_request(pinned)
            except httpx.ConnectError as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    async def aclose(self) -> None:
        for inner in self._inners.values():
            await inner.aclose()
        self._inners.clear()


def _truncate_snippet(raw: bytes) -> str | None:
    clipped = raw[: constants.RESPONSE_SNIPPET_MAX_BYTES]
    text = clipped.decode("utf-8", errors="replace").replace("\x00", "").strip()
    return text[: constants.RESPONSE_SNIPPET_LEN] or None


async def _read_bounded_snippet(response: httpx.Response) -> str | None:
    if response.is_stream_consumed:
        return _truncate_snippet(response.content)
    buf = bytearray()
    limit = constants.RESPONSE_SNIPPET_MAX_BYTES
    async for chunk in response.aiter_raw():
        remaining = limit - len(buf)
        if remaining <= 0:
            break
        buf.extend(chunk[:remaining])
        if len(buf) >= limit:
            break
    return _truncate_snippet(bytes(buf))


def serialize_payload(payload: dict[str, Any]) -> bytes:
    """Compact deterministic UTF-8 JSON encoding for signing and transmission."""
    return json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("utf-8")


async def send_webhook(
    *,
    url: str,
    event_name: str,
    event_id: str,
    payload: dict[str, Any],
    signing_secret: str,
    previous_signing_secret: str | None = None,
    timeout: float = constants.SEND_TIMEOUT_SECONDS,
    allow_http_localhost: bool = False,
    resolver: Resolver | None = None,
    client: httpx.AsyncClient | None = None,
    timestamp: int | None = None,
) -> SendOutcome:
    """Sign and POST one webhook payload with SSRF protection and no redirects; never raises."""
    body = serialize_payload(payload)
    headers = {
        "Content-Type": "application/json",
        "Accept-Encoding": "identity",
        constants.HEADER_EVENT: event_name,
        constants.HEADER_EVENT_ID: event_id,
        constants.HEADER_SIGNATURE: sign_payload(
            body,
            signing_secret,
            timestamp=timestamp,
            previous_secret=previous_signing_secret,
        ),
    }
    try:
        async with asyncio.timeout(timeout):
            if client is not None:
                await resolve_webhook_target(
                    url, allow_http_localhost=allow_http_localhost, resolver=resolver
                )
                async with client.stream(
                    "POST",
                    url,
                    content=body,
                    headers=headers,
                    timeout=timeout,
                    follow_redirects=False,
                ) as response:
                    code = response.status_code
                    snippet = await _read_bounded_snippet(response)
            else:
                transport = PinnedWebhookTransport(
                    allow_http_localhost=allow_http_localhost,
                    resolver=resolver,
                )
                async with (
                    httpx.AsyncClient(
                        transport=transport,
                        follow_redirects=False,
                        trust_env=False,
                        timeout=timeout,
                    ) as http,
                    http.stream(
                        "POST", url, content=body, headers=headers, timeout=timeout
                    ) as response,
                ):
                    code = response.status_code
                    snippet = await _read_bounded_snippet(response)
    except TransientDNSResolutionError:
        return SendOutcome(delivered=False, error_code=constants.ERR_DNS_TRANSIENT, retryable=True)
    except UnsafeURLError as exc:
        return SendOutcome(delivered=False, error_code=exc.code, retryable=False)
    except UnicodeEncodeError:
        return SendOutcome(
            delivered=False, error_code=constants.ERR_INVALID_HEADER, retryable=False
        )
    except (TimeoutError, httpx.TimeoutException):
        return SendOutcome(delivered=False, error_code=constants.ERR_TIMEOUT, retryable=True)
    except (OSError, httpx.HTTPError):
        return SendOutcome(delivered=False, error_code=constants.ERR_NETWORK, retryable=True)

    if 200 <= code < 300:
        return SendOutcome(delivered=True, http_status=code, response_snippet=snippet)
    if 300 <= code < 400:
        return SendOutcome(
            delivered=False,
            http_status=code,
            error_code=constants.ERR_REDIRECT,
            response_snippet=snippet,
            retryable=False,
        )
    return SendOutcome(
        delivered=False,
        http_status=code,
        error_code=constants.ERR_HTTP_STATUS,
        response_snippet=snippet,
        retryable=code >= 400,
    )
