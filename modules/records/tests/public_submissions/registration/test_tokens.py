"""The registration token: bound to tenant, type, event and occurrence; a purpose of its own."""

from __future__ import annotations

import pytest
from sm_records.public_submissions import tokens
from sm_records.public_submissions.registration import tokens as reg

from tests.support.registration_http import TYPE, register, regs

SECRET = "s3cret"
EVENT = "open-day"
EVENT_ID = "11111111-1111-1111-1111-111111111111"
KEY = "20260708T080000Z"
NOW = 1_800_000_000
KW = {"min_fill": 0, "max_age": 3600}


def sign(**over):
    args = {
        "secret": SECRET,
        "tenant": "default",
        "type_key": "regs",
        "digest": "abc123",
        "calendar_slug": "public",
        "event_slug": EVENT,
        "locale": "en",
        "occurrence": KEY,
        "event_id": EVENT_ID,
        "occurrence_key": f"{EVENT_ID}:{KEY}",
        "now": NOW,
        **over,
    }
    return reg.sign_registration(
        args.pop("secret"),
        args.pop("tenant"),
        args.pop("type_key"),
        args.pop("digest"),
        args.pop("calendar_slug"),
        args.pop("event_slug"),
        args.pop("occurrence"),
        args.pop("locale"),
        **args,
    )


def verify(token, **over):
    args = {"tenant": "default", "type_key": "regs", **KW, "now": NOW + 10, **over}
    return reg.verify_registration(
        over.pop("secret", SECRET),
        token,
        args.pop("tenant"),
        args.pop("type_key"),
        **{k: v for k, v in args.items() if k in ("min_fill", "max_age", "now")},
    )


def test_round_trip():
    got = verify(sign())
    assert (got.digest, got.event_slug, got.occurrence, got.issued) == (
        "abc123",
        EVENT,
        KEY,
        NOW,
    )
    assert len(sign().split(".")) == 9
    assert EVENT_ID not in sign()


def test_token_binds_event_and_occurrence():
    good = sign().split(".")
    for index, replacement in enumerate(
        [
            "other1",
            str(NOW + 1),
            "0" * 16,
            "another-calendar",
            "another-event",
            "20260709T080000Z",
            "de",
            "a" * 16,
        ]
    ):
        forged = list(good)
        forged[index] = replacement
        with pytest.raises(tokens.TokenError):
            verify(".".join(forged))
    with pytest.raises(tokens.TokenError):
        verify(sign(), tenant="other")
    with pytest.raises(tokens.TokenError):
        verify(sign(), type_key="other")
    with pytest.raises(tokens.TokenError):
        reg.verify_registration("another-secret", sign(), "default", "regs", **KW, now=NOW + 10)


def test_purpose_labels_differ():
    four = tokens.sign_form(SECRET, "default", "regs", "abc123", now=NOW)
    with pytest.raises(tokens.TokenError):
        verify(four)
    with pytest.raises(tokens.TokenError):
        tokens.verify_form(SECRET, sign(), "default", "regs", **KW, now=NOW + 10)
    # re-signed under the form label over the same parts
    digest, issued, nonce = "abc123", NOW, "00ff00ff00ff00ff"
    claims = (digest, issued, nonce, "public", EVENT, KEY, "en", "a" * 16)
    forged_mac = tokens._mac(SECRET, "form", "default", "regs", *claims)
    with pytest.raises(tokens.TokenError):
        verify(".".join(str(p) for p in (*claims, forged_mac)))


@pytest.mark.parametrize(
    ("event_slug", "key"),
    [
        (EVENT, KEY + "."),
        (EVENT, KEY + "|x"),
        (EVENT, KEY + " "),
        (EVENT, KEY.replace("08", "٠٨")),
        (EVENT.upper(), KEY),
        ("not a slug", KEY),
        (EVENT, "11111111-1111-1111-1111-111111111111:20260708T080000Z"),  # another event's key
        (EVENT, f"{EVENT}:20261308T080000Z"),
        (EVENT, KEY + "\n"),
        (EVENT, "not-a-stamp"),
    ],
)
def test_key_shapes_are_refused_before_the_mac(event_slug, key):
    with pytest.raises(ValueError):
        sign(event_slug=event_slug, occurrence=key)


@pytest.mark.parametrize("junk", ["", "a.b.c", "x" * 400, "a.b.c.d.e.f.g", "é.1.2.3.4.5"])
def test_malformed_tokens(junk):
    with pytest.raises(tokens.TokenError):
        verify(junk)


def test_age_window():
    token = sign()
    with pytest.raises(tokens.TokenError):
        reg.verify_registration(
            SECRET, token, "default", "regs", min_fill=60, max_age=3600, now=NOW + 10
        )
    with pytest.raises(tokens.TokenError):
        reg.verify_registration(
            SECRET, token, "default", "regs", min_fill=0, max_age=5, now=NOW + 10
        )


def test_one_off_and_longest_public_reference():
    token = sign(calendar_slug="a" * 80, event_slug="b" * 200, occurrence="")
    assert verify(token).occurrence == ""
    from sm_records.web.schemas.public_submissions_api import SubmitBody

    assert SubmitBody(token=token, data={}).token == token


async def test_cross_tenant_and_form_tokens_are_expired(reg_site):
    secret = "submissions-test-secret"
    ev = reg_site.event
    foreign = reg.sign_registration(
        secret,
        "a",
        TYPE,
        "abc",
        ev["calendar_slug"],
        ev["event_slug"],
        ev["occurrence"],
        "en",
        event_id=ev["event_id"],
        occurrence_key=ev["key"],
        now=1,
    )
    form = tokens.sign_form(secret, "default", TYPE, "abc", now=1)
    for token in (foreign, form, "x.y", ""):
        resp = await register(reg_site, token=token)
        assert (resp.status_code, resp.json()["code"]) == (400, "form_expired"), token
    assert await regs(reg_site) == []
