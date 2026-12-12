"""Web Push cryptography: RFC 8292 (VAPID ES256 JWT) and RFC 8291 (aes128gcm)."""

from __future__ import annotations

import base64
import json
import os
import struct
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from sm_notifications.core import constants

_P256_POINT_LEN = 65
_P256_SCALAR_LEN = 32
_AUTH_SECRET_LEN = 16
_SALT_LEN = 16
_MAX_VAPID_TTL = 24 * 3600


def b64u_encode(data: bytes) -> str:
    """Base64url without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


_VAPID_HEADER_B64 = b64u_encode(
    json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode("utf-8")
)


def b64u_decode(text: str) -> bytes:
    """Strict base64url decode (tolerating missing ``=`` padding)."""
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("empty base64url value")
    pad = "=" * (-len(cleaned) % 4)
    try:
        return base64.urlsafe_b64decode(cleaned + pad)
    except Exception as exc:
        raise ValueError("invalid base64url encoding") from exc


def public_key_b64u(key: ec.EllipticCurvePublicKey) -> str:
    """Serialize a P-256 public key as an uncompressed base64url point (65 bytes)."""
    raw = key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return b64u_encode(raw)


def generate_vapid_keypair() -> tuple[str, str]:
    """Generate a fresh P-256 VAPID keypair as ``(public_b64u, private_b64u)``."""
    private = ec.generate_private_key(ec.SECP256R1())
    scalar = private.private_numbers().private_value.to_bytes(_P256_SCALAR_LEN, "big")
    return public_key_b64u(private.public_key()), b64u_encode(scalar)


def load_vapid_private_key(raw: str) -> ec.EllipticCurvePrivateKey:
    """Load a VAPID P-256 private key from PEM or a raw 32-byte base64url scalar."""
    text = raw.strip()
    if not text:
        raise ValueError("VAPID private key is empty")
    if "BEGIN" in text:
        loaded = serialization.load_pem_private_key(text.encode("utf-8"), password=None)
        if not isinstance(loaded, ec.EllipticCurvePrivateKey) or not isinstance(
            loaded.curve, ec.SECP256R1
        ):
            raise ValueError("VAPID private key must use P-256 (SECP256R1)")
        return loaded
    scalar_bytes = b64u_decode(text)
    if len(scalar_bytes) != _P256_SCALAR_LEN:
        raise ValueError("VAPID private key must be a 32-byte P-256 scalar or PEM")
    private_value = int.from_bytes(scalar_bytes, "big")
    if private_value <= 0:
        raise ValueError("VAPID private key scalar must be positive")
    return ec.derive_private_key(private_value, ec.SECP256R1())


def validate_push_keys(
    p256dh: str, auth: str
) -> tuple[ec.EllipticCurvePublicKey, bytes, bytes]:
    """Validate subscription ``p256dh`` (65B uncompressed P-256) and ``auth`` (16B)."""
    pub_bytes = b64u_decode(p256dh)
    if len(pub_bytes) != _P256_POINT_LEN or pub_bytes[0] != 0x04:
        raise ValueError("p256dh must be a 65-byte uncompressed P-256 public key")
    try:
        pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_bytes)
    except ValueError as exc:
        raise ValueError("p256dh is not a valid P-256 point") from exc
    auth_bytes = b64u_decode(auth)
    if len(auth_bytes) != _AUTH_SECRET_LEN:
        raise ValueError("auth secret must be 16 bytes")
    return pub_key, pub_bytes, auth_bytes


def validate_vapid_subject(subject: str) -> str:
    """Check that ``subject`` is a ``mailto:`` or ``https://`` URI per RFC 8292."""
    cleaned = subject.strip()
    if not cleaned.startswith(("mailto:", "https://")):
        raise ValueError("vapid_subject must start with mailto: or https://")
    return cleaned


def vapid_headers(
    endpoint: str,
    subject: str,
    private_key: ec.EllipticCurvePrivateKey,
    public_key: str,
    *,
    ttl_seconds: int = constants.PUSH_VAPID_EXP_SECONDS,
    now: int | None = None,
) -> dict[str, str]:
    """Build the RFC 8292 ``Authorization: vapid t=..., k=...`` header."""
    sub = validate_vapid_subject(subject)
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme != "https" or not host:
        raise ValueError("push endpoint must be an https URL")
    host_label = f"[{host}]" if ":" in host else host
    port = parts.port
    aud = (
        f"https://{host_label}:{port}"
        if port is not None and port != 443
        else f"https://{host_label}"
    )
    issued = int(time.time()) if now is None else int(now)
    exp = issued + min(max(1, ttl_seconds), _MAX_VAPID_TTL)
    claims_b64 = b64u_encode(
        json.dumps({"aud": aud, "exp": exp, "sub": sub}, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{_VAPID_HEADER_B64}.{claims_b64}".encode("ascii")
    der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(_P256_SCALAR_LEN, "big") + s.to_bytes(_P256_SCALAR_LEN, "big")
    token = f"{_VAPID_HEADER_B64}.{claims_b64}.{b64u_encode(raw_sig)}"
    return {"Authorization": f"vapid t={token}, k={public_key.strip()}"}


def encrypt_payload(
    plaintext: bytes,
    p256dh: str,
    auth: str,
    *,
    salt: bytes | None = None,
    as_private_key: ec.EllipticCurvePrivateKey | None = None,
    record_size: int = constants.PUSH_RECORD_SIZE,
) -> bytes:
    """Encrypt ``plaintext`` into an RFC 8291 / RFC 8188 ``aes128gcm`` message body."""
    ua_pub, ua_pub_bytes, auth_secret = validate_push_keys(p256dh, auth)
    ephemeral = as_private_key or ec.generate_private_key(ec.SECP256R1())
    as_pub_bytes = ephemeral.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    ecdh_secret = ephemeral.exchange(ec.ECDH(), ua_pub)
    key_info = b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_secret,
        info=key_info,
    ).derive(ecdh_secret)
    nonce_salt = os.urandom(_SALT_LEN) if salt is None else salt
    if len(nonce_salt) != _SALT_LEN:
        raise ValueError("salt must be 16 bytes")
    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=nonce_salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=nonce_salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)
    # RFC 8188 single final record: plaintext followed by delimiter octet 0x02.
    ciphertext = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    header = nonce_salt + struct.pack("!IB", record_size, len(as_pub_bytes)) + as_pub_bytes
    return header + ciphertext
