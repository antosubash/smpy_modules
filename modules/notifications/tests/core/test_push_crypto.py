"""Tests for sealed VAPID settings, RFC 8292 VAPID JWT, RFC 8291 aes128gcm, and SSRF guard."""

from __future__ import annotations

import json
import os
import struct

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sm_notifications.core import crypto
from sm_notifications.core.settings import NotificationsSettings
from sm_notifications.core.tokens import PREVIOUS_ENV
from sm_notifications.delivery.push_crypto import (
    b64u_decode,
    b64u_encode,
    encrypt_payload,
    generate_vapid_keypair,
    load_vapid_private_key,
    public_key_b64u,
    validate_push_keys,
    vapid_headers,
)
from sm_notifications.delivery.push_transport import (
    ensure_public_endpoint,
    validate_push_endpoint,
)


def _decrypt_rfc8291(
    body: bytes, ua_private: ec.EllipticCurvePrivateKey, auth_secret: bytes
) -> bytes:
    """Independent RFC 8291 / RFC 8188 aes128gcm decryptor to verify our encryptor."""
    salt = body[:16]
    _rs, idlen = struct.unpack("!IB", body[16:21])
    as_pub_bytes = body[21 : 21 + idlen]
    ciphertext = body[21 + idlen :]

    ua_pub_bytes = ua_private.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    as_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub_bytes)
    ecdh = ua_private.exchange(ec.ECDH(), as_pub)
    key_info = b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes
    ikm = HKDF(algorithm=hashes.SHA256(), length=32, salt=auth_secret, info=key_info).derive(ecdh)
    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)
    padded = AESGCM(cek).decrypt(nonce, ciphertext, None)
    assert padded.endswith(b"\x02")
    return padded[:-1]


def test_sealed_vapid_private_key_round_trip_and_rotation(monkeypatch):
    crypto._warned_plaintext.clear()
    crypto._warned_v1.clear()
    prev = crypto._secret_provider
    crypto.set_secret_provider(lambda: "current-secret-key")
    try:
        settings = NotificationsSettings(vapid_private_key="raw-vapid-scalar")
        dumped = settings.model_dump()
        sealed = dumped["vapid_private_key"]
        assert sealed.startswith(crypto.ENC_V2)
        assert "raw-vapid-scalar" not in sealed
        assert crypto.decrypt_value(sealed, "vapid_private_key") == "raw-vapid-scalar"

        # Rotate key: old secret moves to SM_SECRET_KEY_PREVIOUS.
        crypto.set_secret_provider(lambda: "new-secret-key")
        monkeypatch.setenv(PREVIOUS_ENV, "current-secret-key")
        assert crypto.decrypt_value(sealed, "vapid_private_key") == "raw-vapid-scalar"
        rotated = crypto.reencrypt_value(sealed, "vapid_private_key")
        assert rotated is not None and rotated.startswith(crypto.ENC_V2)

        # Without previous key, rotated value opens with new secret alone; old sealed fails closed.
        monkeypatch.delenv(PREVIOUS_ENV, raising=False)
        assert crypto.decrypt_value(rotated, "vapid_private_key") == "raw-vapid-scalar"
        assert crypto.reencrypt_value(rotated, "vapid_private_key") is None
        with pytest.raises(crypto.NotificationsKeyUnreadableError):
            crypto.decrypt_value(sealed, "vapid_private_key")
    finally:
        crypto._secret_provider = prev


def test_vapid_jwt_signature_verifies_for_raw_and_pem_keys():
    pub_b64, priv_b64 = generate_vapid_keypair()
    raw_key = load_vapid_private_key(priv_b64)
    pem = raw_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    pem_key = load_vapid_private_key(pem)

    for key in (raw_key, pem_key):
        headers = vapid_headers(
            "https://fcm.googleapis.com/fcm/send/abc",
            "mailto:ops@example.com",
            key,
            pub_b64,
            now=1_700_000_000,
        )
        auth = headers["Authorization"]
        assert auth.startswith("vapid t=")
        token_part, key_part = auth.removeprefix("vapid ").split(", ")
        assert key_part == f"k={pub_b64}"
        jwt_str = token_part.removeprefix("t=")
        hdr_b64, body_b64, sig_b64 = jwt_str.split(".")
        assert json.loads(b64u_decode(hdr_b64)) == {"typ": "JWT", "alg": "ES256"}
        claims = json.loads(b64u_decode(body_b64))
        assert claims["aud"] == "https://fcm.googleapis.com"
        assert claims["sub"] == "mailto:ops@example.com"
        assert claims["exp"] == 1_700_000_000 + 12 * 3600

        raw_sig = b64u_decode(sig_b64)
        assert len(raw_sig) == 64
        der = encode_dss_signature(
            int.from_bytes(raw_sig[:32], "big"), int.from_bytes(raw_sig[32:], "big")
        )
        pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64u_decode(pub_b64))
        pub_key.verify(der, f"{hdr_b64}.{body_b64}".encode("ascii"), ec.ECDSA(hashes.SHA256()))


def test_rfc8291_aes128gcm_round_trip():
    ua_private = ec.generate_private_key(ec.SECP256R1())
    p256dh = public_key_b64u(ua_private.public_key())
    auth_secret = os.urandom(16)
    auth_b64 = b64u_encode(auth_secret)
    validate_push_keys(p256dh, auth_b64)

    plaintext = b'{"title":"Hello","body":"Web Push!"}'
    encrypted = encrypt_payload(plaintext, p256dh, auth_b64)
    assert _decrypt_rfc8291(encrypted, ua_private, auth_secret) == plaintext


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://fcm.googleapis.com/fcm/send/1",
        "https://localhost/push",
        "https://app.local/push",
        "https://service.internal/push",
        "https://127.0.0.1/push",
        "https://10.0.0.5/push",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/push",
        "https://[::ffff:127.0.0.1]/push",
        "https://user:pass@fcm.googleapis.com/push",
        "https://fcm.googleapis.com/push with space",
    ],
)
def test_validate_push_endpoint_rejects_ssrf_and_invalid_urls(bad_url: str):
    with pytest.raises(ValueError):
        validate_push_endpoint(bad_url)


async def test_ensure_public_endpoint_blocks_dns_rebinding():
    async def _private_dns(_host: str, _port: int) -> list[str]:
        return ["10.0.0.42"]

    async def _public_dns(_host: str, _port: int) -> list[str]:
        return ["142.250.185.10"]

    with pytest.raises(ValueError, match="non-public"):
        await ensure_public_endpoint("https://push.example.com/sub/1", resolver=_private_dns)

    await ensure_public_endpoint("https://push.example.com/sub/1", resolver=_public_dns)


@pytest.mark.parametrize(
    ("endpoint", "expected_aud"),
    [
        ("https://FCM.GoogleAPIs.com/fcm/send/1", "https://fcm.googleapis.com"),
        ("https://push.example.com:443/sub/1", "https://push.example.com"),
        ("https://push.example.com:8443/sub/1", "https://push.example.com:8443"),
        ("https://[2001:db8::1]/sub/1", "https://[2001:db8::1]"),
        ("https://[2001:db8::1]:8443/sub/1", "https://[2001:db8::1]:8443"),
    ],
)
def test_vapid_aud_origin_normalization(endpoint: str, expected_aud: str):
    pub_b64, priv_b64 = generate_vapid_keypair()
    headers = vapid_headers(
        endpoint,
        "mailto:ops@example.com",
        load_vapid_private_key(priv_b64),
        pub_b64,
        now=1_700_000_000,
    )
    jwt_str = headers["Authorization"].removeprefix("vapid t=").split(", ")[0]
    claims = json.loads(b64u_decode(jwt_str.split(".")[1]))
    assert claims["aud"] == expected_aud


def test_vapid_ttl_is_clamped_to_bounds():
    pub_b64, priv_b64 = generate_vapid_keypair()
    key = load_vapid_private_key(priv_b64)
    low = vapid_headers(
        "https://push.example.com/1", "mailto:a@b.c", key, pub_b64, ttl_seconds=0, now=100
    )
    high = vapid_headers(
        "https://push.example.com/1", "mailto:a@b.c", key, pub_b64, ttl_seconds=999_999, now=100
    )
    low_exp = json.loads(b64u_decode(low["Authorization"].split("t=")[1].split(".")[1]))["exp"]
    high_exp = json.loads(b64u_decode(high["Authorization"].split("t=")[1].split(".")[1]))["exp"]
    assert low_exp == 101
    assert high_exp == 100 + 24 * 3600
