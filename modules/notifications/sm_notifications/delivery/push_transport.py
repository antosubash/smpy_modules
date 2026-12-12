"""SSRF-guarded HTTP transport and payload builder for Web Push delivery."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric import ec

from sm_notifications.core import constants
from sm_notifications.delivery.message import absolute
from sm_notifications.delivery.push_crypto import encrypt_payload, vapid_headers
from sm_notifications.models import Notification

_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_BLOCKED_HOSTS = frozenset({"localhost"})


class PushStatus(StrEnum):
    SENT = "sent"
    GONE = "gone"
    REJECTED = "rejected"
    TRANSIENT = "transient"
    TIMEOUT = "timeout"


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _parse_literal_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    cleaned = host.strip("[]").split("%", 1)[0]
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        return None


def validate_push_endpoint(url: str) -> str:
    """Validate that ``url`` is an HTTPS push endpoint with no private/loopback target."""
    cleaned = url.strip()
    if not cleaned or len(cleaned) > constants.PUSH_ENDPOINT_LEN:
        raise ValueError(f"endpoint must be 1-{constants.PUSH_ENDPOINT_LEN} characters")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in cleaned):
        raise ValueError("endpoint must not contain whitespace or control characters")
    parts = urlsplit(cleaned)
    if parts.scheme != "https":
        raise ValueError("endpoint must use https")
    if parts.username or parts.password:
        raise ValueError("endpoint must not contain credentials")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise ValueError("endpoint must include a hostname")
    port = parts.port
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("endpoint port must be between 1 and 65535")
    if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise ValueError("endpoint hostname is not allowed")
    literal = _parse_literal_ip(host)
    if literal is not None and not _is_public_ip(literal):
        raise ValueError("endpoint IP address must be public")
    return cleaned


async def _resolve_host_ips(host: str, port: int) -> list[str]:
    infos = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


Resolver = Callable[[str, int], Awaitable[list[str]]]


async def ensure_public_endpoint(url: str, *, resolver: Resolver | None = None) -> None:
    """Verify ``url`` is valid and every DNS-resolved IP is globally routable."""
    cleaned = validate_push_endpoint(url)
    parts = urlsplit(cleaned)
    host = (parts.hostname or "").rstrip(".")
    if _parse_literal_ip(host) is not None:
        return
    port = parts.port or 443
    resolve = resolver or _resolve_host_ips
    addrs = await resolve(host, port)
    if not addrs:
        raise ValueError("endpoint hostname did not resolve")
    for raw_addr in addrs:
        parsed = _parse_literal_ip(raw_addr)
        if parsed is None or not _is_public_ip(parsed):
            raise ValueError("endpoint resolved to a non-public IP address")


def _encode_payload(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _trim_field(data: dict[str, Any], field: str, *, empty: Any) -> bytes:
    encoded = _encode_payload(data)
    text = str(data[field] or "")
    while text and len(encoded) > constants.PUSH_PAYLOAD_MAX_BYTES:
        excess = len(encoded) - constants.PUSH_PAYLOAD_MAX_BYTES
        step = max(1, min(len(text), max(16, excess // 2)))
        text = text[: len(text) - step]
        data[field] = f"{text}…" if text else empty
        encoded = _encode_payload(data)
    return encoded


def build_push_payload(note: Notification, public_base_url: str) -> bytes:
    """Encode a notification as a compact UTF-8 JSON payload within the push byte cap."""
    data: dict[str, Any] = {
        "id": str(note.id),
        "kind": note.kind,
        "title": note.title,
        "body": note.body,
        "link": absolute(public_base_url, note.link) if note.link else None,
    }
    encoded = _encode_payload(data)
    if len(encoded) <= constants.PUSH_PAYLOAD_MAX_BYTES:
        return encoded
    if data["body"]:
        encoded = _trim_field(data, "body", empty=None)
    if len(encoded) > constants.PUSH_PAYLOAD_MAX_BYTES and data["link"]:
        data["link"] = None
        encoded = _encode_payload(data)
    if len(encoded) > constants.PUSH_PAYLOAD_MAX_BYTES and data["title"]:
        encoded = _trim_field(data, "title", empty="")
    return encoded


async def send_push(
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    payload: bytes,
    vapid_private_key: ec.EllipticCurvePrivateKey,
    vapid_public_key: str,
    vapid_subject: str,
    timeout: float = constants.SEND_TIMEOUT_SECONDS,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> PushStatus:
    """Encrypt and POST one Web Push message within ``timeout``; never raises."""
    try:
        async with asyncio.timeout(timeout):
            await ensure_public_endpoint(endpoint, resolver=resolver)
            ciphertext = encrypt_payload(payload, p256dh, auth)
            headers = {
                "Content-Type": "application/octet-stream",
                "Content-Encoding": "aes128gcm",
                "TTL": str(constants.PUSH_TTL_SECONDS),
                **vapid_headers(endpoint, vapid_subject, vapid_private_key, vapid_public_key),
            }
            if client is not None:
                response = await client.post(
                    endpoint, content=ciphertext, headers=headers, timeout=timeout
                )
            else:
                async with httpx.AsyncClient(follow_redirects=False, timeout=timeout) as http:
                    response = await http.post(
                        endpoint, content=ciphertext, headers=headers, timeout=timeout
                    )
    except (TimeoutError, httpx.TimeoutException):
        return PushStatus.TIMEOUT
    except ValueError:
        return PushStatus.REJECTED
    except (OSError, httpx.HTTPError):
        return PushStatus.TRANSIENT

    code = response.status_code
    if 200 <= code < 300:
        return PushStatus.SENT
    if code in (404, 410):
        return PushStatus.GONE
    if code == 429 or code >= 500:
        return PushStatus.TRANSIENT
    return PushStatus.REJECTED
