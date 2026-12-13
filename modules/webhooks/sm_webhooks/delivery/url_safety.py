"""SSRF address guard and webhook URL validation.

Shares the address-classification rules with ``sm_images`` and ``sm_events``
(pinned by ``scripts/tests/parity_ssrf.py``). Webhook endpoints require HTTPS
by default, reject userinfo and private/loopback/link-local/metadata/IPv4-mapped
targets, and optionally allow ``http://localhost`` / ``http://127.0.0.1`` /
``http://[::1]`` only when ``allow_http_localhost=True`` is explicitly enabled.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable
from typing import Final

import httpx

from sm_webhooks.core import constants

__all__ = [
    "ALWAYS_DENIED",
    "DEFAULT_ALLOWED_PORTS",
    "TransientDNSResolutionError",
    "UnsafeURLError",
    "check_url",
    "is_public_address",
    "resolve_public",
    "resolve_webhook_target",
    "validate_webhook_url",
]

logger = logging.getLogger(__name__)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

ALLOWED_SCHEMES: Final = frozenset({"http", "https"})
DEFAULT_ALLOWED_PORTS: Final = frozenset({80, 443})
_DEFAULT_PORTS: Final = {"http": 80, "https": 443}
_LOCALHOST_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1"})

_BLOCKED_NETWORKS: Final = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "100.64.0.0/10",
        "169.254.0.0/16",
        "192.0.0.0/24",
        "198.18.0.0/15",
        "::/96",
        "fc00::/7",
        "fe80::/10",
    )
)
ALWAYS_DENIED: Final = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "::1/128",
        "0.0.0.0/8",
        "::/128",
        "169.254.0.0/16",
        "fe80::/10",
        "224.0.0.0/4",
        "ff00::/8",
        "255.255.255.255/32",
        "100.100.100.200/32",
        "168.63.129.16/32",
        "192.0.0.192/32",
        "fd00:c1::/32",
        "fd20:ce::254/128",
        "fd00:ec2::/32",
    )
)
_NAT64: Final = ipaddress.IPv6Network("64:ff9b::/96")
_V4_COMPATIBLE: Final = ipaddress.IPv6Network("::/96")


class UnsafeURLError(ValueError):
    """A URL that must not be dialled. ``code`` is a safe constant."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TransientDNSResolutionError(OSError):
    """Temporary DNS resolution failure (e.g. ``EAI_AGAIN``); caller should retry."""


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses an IPv6 address maps, translates or tunnels to."""
    found: list[ipaddress.IPv4Address] = []
    if ip.ipv4_mapped is not None:
        found.append(ip.ipv4_mapped)
    if ip in _NAT64 or ip in _V4_COMPATIBLE:
        found.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    if ip.sixtofour is not None:
        found.append(ip.sixtofour)
    if ip.teredo is not None:
        found.extend(ip.teredo)
    return found


def is_public_address(ip: IPAddress) -> bool:
    """Whether ``ip`` is publicly routable in every sense."""
    if isinstance(ip, ipaddress.IPv6Address) and any(
        not is_public_address(v4) for v4 in _embedded_ipv4(ip)
    ):
        return False
    if any(ip in net for net in ALWAYS_DENIED if net.version == ip.version) or any(
        ip in net for net in _BLOCKED_NETWORKS if net.version == ip.version
    ):
        return False
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
    ):
        return False
    return ip.is_global


def check_url(
    url: str | httpx.URL, *, allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS
) -> tuple[str, int]:
    """The syntactic half of the guard: scheme, userinfo, host and port."""
    try:
        parsed = url if isinstance(url, httpx.URL) else httpx.URL(url.strip())
    except (httpx.InvalidURL, TypeError, ValueError) as error:
        raise UnsafeURLError("invalid_url") from error
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError("invalid_scheme")
    if parsed.userinfo:
        raise UnsafeURLError("userinfo_not_allowed")
    try:
        host = parsed.raw_host.decode("ascii")
    except UnicodeDecodeError as error:
        raise UnsafeURLError("invalid_url") from error
    if not host:
        raise UnsafeURLError("missing_host")
    if parsed.port == 0:
        raise UnsafeURLError("invalid_url")
    port = parsed.port or _DEFAULT_PORTS[scheme]
    if port not in allowed_ports:
        raise UnsafeURLError("port_not_allowed")
    return host, port


def _parse_ip(address: str) -> IPAddress:
    """A resolved address without its IPv6 zone id; unparsable fails closed."""
    try:
        return ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError as error:
        raise UnsafeURLError("non_public_address") from error


def resolve_public(
    url: str | httpx.URL, *, allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS
) -> tuple[str, tuple[str, ...]]:
    """Resolve ``url``'s host and require every address to be public."""
    host, port = check_url(url, allowed_ports=allowed_ports)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise UnsafeURLError("unresolvable_host") from error
    if not infos:
        raise UnsafeURLError("unresolvable_host")
    ips: list[str] = []
    for info in infos:
        ip = _parse_ip(str(info[4][0]))
        if not is_public_address(ip):
            logger.warning("Blocked fetch of a non-public address")
            raise UnsafeURLError("non_public_address")
        if str(ip) not in ips:
            ips.append(str(ip))
    return host, tuple(ips)


Resolver = Callable[[str, int], Awaitable[list[str]]]


async def _default_resolver(host: str, port: int) -> list[str]:
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    except TimeoutError as error:
        raise TransientDNSResolutionError("dns_timeout") from error
    except socket.gaierror as error:
        if error.errno == socket.EAI_AGAIN:
            raise TransientDNSResolutionError("dns_try_again") from error
        raise UnsafeURLError("unresolvable_host") from error
    except (OSError, UnicodeError) as error:
        raise UnsafeURLError("unresolvable_host") from error
    return [str(info[4][0]) for info in infos]


def _is_allowed_localhost(host: str) -> bool:
    return host.rstrip(".").lower() in _LOCALHOST_HOSTS


def validate_webhook_url(url: str, *, allow_http_localhost: bool = False) -> tuple[str, str, int]:
    """Validate syntax and scheme policy for a webhook URL. Returns ``(cleaned, host, port)``."""
    cleaned = url.strip()
    if not cleaned or len(cleaned) > constants.URL_LEN:
        raise UnsafeURLError("invalid_url")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in cleaned):
        raise UnsafeURLError("invalid_url")
    try:
        parsed = httpx.URL(cleaned)
    except (httpx.InvalidURL, TypeError, ValueError) as error:
        raise UnsafeURLError("invalid_url") from error
    scheme = parsed.scheme.lower()
    if parsed.userinfo:
        raise UnsafeURLError("userinfo_not_allowed")
    try:
        host = parsed.raw_host.decode("ascii")
    except UnicodeDecodeError as error:
        raise UnsafeURLError("invalid_url") from error
    if not host:
        raise UnsafeURLError("missing_host")
    if parsed.port == 0:
        raise UnsafeURLError("invalid_url")
    port = parsed.port or _DEFAULT_PORTS.get(scheme, 0)
    if not (1 <= port <= 65535):
        raise UnsafeURLError("invalid_url")
    is_local = _is_allowed_localhost(host)
    if scheme == "https":
        if not (allow_http_localhost and is_local):
            try:
                literal = ipaddress.ip_address(host.strip("[]"))
            except ValueError:
                literal = None
            if literal is not None and not is_public_address(literal):
                raise UnsafeURLError("non_public_address")
        return cleaned, host, port
    if scheme == "http" and allow_http_localhost and is_local:
        return cleaned, host, port
    raise UnsafeURLError("https_required")


async def resolve_webhook_target(
    url: str,
    *,
    allow_http_localhost: bool = False,
    resolver: Resolver | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Validate ``url``, resolve DNS, and return ``(host, validated_ips)``."""
    _, host, port = validate_webhook_url(url, allow_http_localhost=allow_http_localhost)
    allow_local = allow_http_localhost and _is_allowed_localhost(host)
    resolve = resolver or _default_resolver
    raw_addrs = await resolve(host, port)
    if not raw_addrs:
        raise UnsafeURLError("unresolvable_host")
    ips: list[str] = []
    for raw in raw_addrs:
        ip = _parse_ip(raw)
        if allow_local and ip.is_loopback:
            if str(ip) not in ips:
                ips.append(str(ip))
            continue
        if not is_public_address(ip):
            logger.warning("Blocked webhook target resolving to a non-public address")
            raise UnsafeURLError("non_public_address")
        if str(ip) not in ips:
            ips.append(str(ip))
    if not ips:
        raise UnsafeURLError("unresolvable_host")
    return host, tuple(ips)
