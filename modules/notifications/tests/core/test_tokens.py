"""Signed one-click email unsubscribe tokens: signing, expiry, tampering, isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sm_notifications.core import constants, tokens

SECRET = "notifications-test-secret-key"
NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)


def _app(secret: str = SECRET) -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(sm=SimpleNamespace(settings=SimpleNamespace(secret_key=secret)))
    )


def test_sign_and_parse_round_trip():
    tok = tokens.sign(SECRET, tenant_id="default", user_id="u1", scope="demo.alpha", now=NOW)
    res = tokens.parse(SECRET, tok, now=NOW + timedelta(days=1))
    assert res.status is tokens.TokenStatus.VALID
    assert res.claims is not None
    assert (res.claims.tenant_id, res.claims.user_id, res.claims.scope) == (
        "default",
        "u1",
        "demo.alpha",
    )


def test_sign_all_kinds_scope():
    tok = tokens.sign(
        SECRET, tenant_id="acme", user_id="u-42", scope=constants.UNSUBSCRIBE_SCOPE_ALL, now=NOW
    )
    res = tokens.parse(SECRET, tok, now=NOW)
    assert res.status is tokens.TokenStatus.VALID
    assert res.claims is not None and res.claims.scope == "*"


def test_expired_token_is_rejected():
    tok = tokens.sign(
        SECRET, tenant_id="default", user_id="u1", scope="demo.alpha", now=NOW, ttl_seconds=60
    )
    assert (
        tokens.parse(SECRET, tok, now=NOW + timedelta(seconds=59)).status
        is tokens.TokenStatus.VALID
    )
    expired = tokens.parse(SECRET, tok, now=NOW + timedelta(seconds=60))
    assert expired.status is tokens.TokenStatus.EXPIRED


def test_tampering_and_wrong_secret_fail():
    tok = tokens.sign(SECRET, tenant_id="default", user_id="u1", scope="demo.alpha", now=NOW)
    payload, mac = tok.split(".")
    flipped_mac = ("A" if mac[0] != "A" else "B") + mac[1:]
    flipped_payload = ("A" if payload[0] != "A" else "B") + payload[1:]
    assert (
        tokens.parse(SECRET, f"{payload}.{flipped_mac}", now=NOW).status
        is tokens.TokenStatus.INVALID
    )
    assert (
        tokens.parse(SECRET, f"{flipped_payload}.{mac}", now=NOW).status
        is tokens.TokenStatus.INVALID
    )
    assert tokens.parse("other-secret", tok, now=NOW).status is tokens.TokenStatus.INVALID


def test_purpose_isolation():
    other = tokens.sign(
        SECRET,
        tenant_id="default",
        user_id="u1",
        scope="demo.alpha",
        now=NOW,
        purpose="sm_notifications:other:v1",
    )
    assert tokens.parse(SECRET, other, now=NOW).status is tokens.TokenStatus.INVALID


def test_malformed_oversized_and_non_ascii_tokens_are_invalid():
    oversized_structured = f"{'a' * (tokens.MAX_TOKEN - 10)}.{'b' * 10}"
    assert len(oversized_structured) == tokens.MAX_TOKEN + 1
    for bad in ("", "no-dot", "a.b.c", ".mac", "payload.", "é.é", oversized_structured):
        assert tokens.parse(SECRET, bad, now=NOW).status is tokens.TokenStatus.INVALID
    assert tokens.parse("", "a.b", now=NOW).status is tokens.TokenStatus.INVALID


@pytest.mark.parametrize(
    "user_id,scope",
    [
        ("u" * constants.USER_ID_LEN, "k" * constants.KIND_LEN),
        ("é" * constants.USER_ID_LEN, "k" * constants.KIND_LEN),
        ("🔔" * constants.USER_ID_LEN, "🔔" * constants.KIND_LEN),
    ],
)
def test_max_length_ascii_and_unicode_round_trip(user_id, scope):
    tok = tokens.sign(SECRET, tenant_id="t" * 50, user_id=user_id, scope=scope, now=NOW)
    assert len(tok) <= tokens.MAX_TOKEN
    res = tokens.parse(SECRET, tok, now=NOW)
    assert res.status is tokens.TokenStatus.VALID
    assert res.claims is not None
    assert (res.claims.user_id, res.claims.scope) == (user_id, scope)


def test_secret_rotation_accepts_previous_keys_and_enforces_expiry_and_tenant(monkeypatch, caplog):
    old_tok = tokens.sign(
        "old-key", tenant_id="acme", user_id="u1", scope="demo.alpha", now=NOW, ttl_seconds=60
    )
    older_tok = tokens.sign(
        "older-key", tenant_id="acme", user_id="u2", scope="*", now=NOW, ttl_seconds=60
    )
    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", "")
    assert tokens.parse("new-key", old_tok, now=NOW).status is tokens.TokenStatus.INVALID

    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", "old-key")
    assert tokens.parse("new-key", old_tok, now=NOW).status is tokens.TokenStatus.VALID
    assert tokens.parse("new-key", older_tok, now=NOW).status is tokens.TokenStatus.INVALID

    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", '["old-key", "older-key"]')
    assert tokens.parse("new-key", old_tok, now=NOW).status is tokens.TokenStatus.VALID
    assert tokens.parse("new-key", older_tok, now=NOW).status is tokens.TokenStatus.VALID
    assert (
        tokens.verify(_app("new-key"), old_tok, resolved_tenant="other", now=NOW).status
        is tokens.TokenStatus.INVALID
    )
    assert (
        tokens.verify(
            _app("new-key"), old_tok, resolved_tenant="acme", now=NOW + timedelta(seconds=60)
        ).status
        is tokens.TokenStatus.EXPIRED
    )

    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", "[not-valid-json")
    assert tokens.parse("new-key", old_tok, now=NOW).status is tokens.TokenStatus.INVALID
    assert "SM_SECRET_KEY_PREVIOUS" in caplog.text


def test_verify_enforces_tenant_match_even_when_expired():
    tok = tokens.sign(
        SECRET, tenant_id="acme", user_id="u1", scope="demo.alpha", now=NOW, ttl_seconds=60
    )
    app = _app()
    assert (
        tokens.verify(app, tok, resolved_tenant="acme", now=NOW).status is tokens.TokenStatus.VALID
    )
    assert tokens.verify(app, tok, resolved_tenant=None, now=NOW).status is tokens.TokenStatus.VALID
    assert (
        tokens.verify(app, tok, resolved_tenant="other", now=NOW).status
        is tokens.TokenStatus.INVALID
    )
    # Foreign tenant + expired must still be INVALID, never leaking expiry.
    assert (
        tokens.verify(app, tok, resolved_tenant="other", now=NOW + timedelta(minutes=5)).status
        is tokens.TokenStatus.INVALID
    )
    assert (
        tokens.verify(app, tok, resolved_tenant="acme", now=NOW + timedelta(minutes=5)).status
        is tokens.TokenStatus.EXPIRED
    )


def test_verify_refuses_when_host_has_no_secret():
    tok = tokens.sign(SECRET, tenant_id="default", user_id="u1", scope="demo.alpha", now=NOW)
    assert (
        tokens.verify(_app(""), tok, resolved_tenant="default", now=NOW).status
        is tokens.TokenStatus.INVALID
    )


def test_unsubscribe_link_requires_https_origin_and_secret():
    rt_ok = SimpleNamespace(public_base_url="https://app.example.org/", signing_secret=SECRET)
    url = tokens.unsubscribe_link(rt_ok, tenant_id="default", user_id="u1", scope="demo.k", now=NOW)
    assert url is not None
    assert url.startswith("https://app.example.org/notifications/unsubscribe/")

    for bad_origin in (
        "",
        "/relative",
        "http://app.example.org",
        "ftp://app.example.org",
        "https://:443",
        "https://app.example.org:bogus",
        "https://app.example.org:65536",
        "https://foo|bar.example.org",
        "https://bad%host.example.org",
        "https://app.example.org/bad|path",
        "https://user:pass@app.example.org",
        "https://app.example.org?x=1",
        "https://app.example.org#frag",
        "https://app.example.org\r\nX-Inject: 1",
    ):
        rt = SimpleNamespace(public_base_url=bad_origin, signing_secret=SECRET)
        assert (
            tokens.unsubscribe_link(rt, tenant_id="default", user_id="u1", scope="demo.k") is None
        )

    rt_no_secret = SimpleNamespace(public_base_url="https://app.example.org", signing_secret="")
    assert (
        tokens.unsubscribe_link(rt_no_secret, tenant_id="default", user_id="u1", scope="demo.k")
        is None
    )


def test_sign_rejects_invalid_inputs():
    with pytest.raises(ValueError, match="secret"):
        tokens.sign("", tenant_id="default", user_id="u1", scope="demo.k")
    with pytest.raises(ValueError, match="tenant"):
        tokens.sign(SECRET, tenant_id="platform", user_id="u1", scope="demo.k")
    with pytest.raises(ValueError, match="user_id"):
        tokens.sign(SECRET, tenant_id="default", user_id="", scope="demo.k")
    with pytest.raises(ValueError, match="scope"):
        tokens.sign(SECRET, tenant_id="default", user_id="u1", scope="")
    with pytest.raises(ValueError, match="ttl_seconds"):
        tokens.sign(SECRET, tenant_id="default", user_id="u1", scope="demo.k", ttl_seconds=0)
