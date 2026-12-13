"""HMAC-SHA256 webhook payload signing and verification."""

from __future__ import annotations

import hashlib
import hmac
import time


def _digest(secret: str, timestamp: int, body: bytes) -> str:
    signed = f"{timestamp}.".encode("ascii") + body
    return hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()


def sign_payload(
    body: bytes,
    secret: str,
    *,
    timestamp: int | None = None,
    previous_secret: str | None = None,
) -> str:
    """Build ``X-Webhook-Signature``: ``t=<unix_ts>,v1=<hex>[,v1=<prev_hex>]``."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    parts = [f"t={ts}", f"v1={_digest(secret, ts, body)}"]
    if previous_secret:
        parts.append(f"v1={_digest(previous_secret, ts, body)}")
    return ",".join(parts)


def verify_signature(
    body: bytes,
    header: str,
    secret: str,
    *,
    tolerance_seconds: int = 300,
    now: int | None = None,
) -> bool:
    """Verify ``X-Webhook-Signature`` in constant time with replay-window checking."""
    if not header or not secret:
        return False
    timestamp: int | None = None
    signatures: list[str] = []
    for item in header.split(","):
        key, sep, value = item.strip().partition("=")
        if not sep:
            continue
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                return False
        elif key == "v1" and value:
            signatures.append(value)
    if timestamp is None or not signatures:
        return False
    current = int(time.time()) if now is None else int(now)
    if tolerance_seconds >= 0 and abs(current - timestamp) > tolerance_seconds:
        return False
    expected = _digest(secret, timestamp, body)
    return any(hmac.compare_digest(expected, candidate) for candidate in signatures)
