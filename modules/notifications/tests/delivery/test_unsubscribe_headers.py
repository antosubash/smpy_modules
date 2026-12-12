"""RFC 8058 List-Unsubscribe headers on immediate and digest notification emails."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.core import constants, tokens
from sm_notifications.delivery.claim import claim_batch
from sm_notifications.delivery.digest import run_digest
from sm_notifications.delivery.send import deliver_batch
from sm_notifications.models import Delivery, Notification, UserSettings

from tests.delivery.support import BASE, FakeRuntime, add_pending

AT_HOUR = datetime(2026, 12, 12, 7, 0, 5, tzinfo=UTC)


def _extract_token(header_value: str) -> str:
    prefix = f"<{BASE}{constants.UNSUBSCRIBE_PREFIX}"
    assert header_value.startswith(prefix) and header_value.endswith(">")
    return header_value[len(prefix) : -1]


async def test_immediate_email_carries_kind_scoped_list_unsubscribe_headers(db, captured_mail):
    now = utcnow()
    await add_pending(db, "u1", at=now)
    await db.commit()
    runtime = FakeRuntime({"u1": "u1@example.com"})
    claimed = await claim_batch(db, now)
    await db.commit()
    stats = await deliver_batch(runtime, db, claimed, now=now)
    assert stats.sent == 1
    (msg,) = captured_mail.messages
    assert msg.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    tok = _extract_token(msg.headers["List-Unsubscribe"])
    res = tokens.parse(runtime.signing_secret, tok, now=now)
    assert res.status is tokens.TokenStatus.VALID
    assert res.claims is not None
    assert (res.claims.tenant_id, res.claims.user_id, res.claims.scope) == (
        "default",
        "u1",
        "demo.k",
    )


async def test_immediate_email_omits_headers_without_public_origin_or_secret(db, captured_mail):
    now = utcnow()
    await add_pending(db, "u1", at=now)
    await db.commit()
    claimed = await claim_batch(db, now)
    await db.commit()
    await deliver_batch(
        FakeRuntime({"u1": "u1@example.com"}, public_base_url=""), db, claimed, now=now
    )
    (msg,) = captured_mail.messages
    assert "List-Unsubscribe" not in msg.headers
    assert "List-Unsubscribe-Post" not in msg.headers

    captured_mail.messages.clear()
    await add_pending(db, "u2", at=now)
    await db.commit()
    claimed2 = await claim_batch(db, now)
    await db.commit()
    await deliver_batch(
        FakeRuntime({"u2": "u2@example.com"}, signing_secret=""), db, claimed2, now=now
    )
    captured_mail.messages.clear()
    await add_pending(db, "u3", at=now)
    await db.commit()
    claimed3 = await claim_batch(db, now)
    await db.commit()
    await deliver_batch(
        FakeRuntime({"u3": "u3@example.com"}, public_base_url="http://app.example.com"),
        db,
        claimed3,
        now=now,
    )
    (msg3,) = captured_mail.messages
    assert "List-Unsubscribe" not in msg3.headers
    assert "List-Unsubscribe-Post" not in msg3.headers


async def test_immediate_email_unicode_max_user_id_has_parseable_header(db, captured_mail):
    now = utcnow()
    uid = "é" * constants.USER_ID_LEN
    await add_pending(db, uid, at=now)
    await db.commit()
    runtime = FakeRuntime({uid: "u@example.com"})
    claimed = await claim_batch(db, now)
    await db.commit()
    stats = await deliver_batch(runtime, db, claimed, now=now)
    assert stats.sent == 1
    (msg,) = captured_mail.messages
    tok = _extract_token(msg.headers["List-Unsubscribe"])
    res = tokens.parse(runtime.signing_secret, tok, now=now)
    assert res.status is tokens.TokenStatus.VALID
    assert res.claims is not None and res.claims.user_id == uid


async def test_digest_email_carries_all_kinds_list_unsubscribe_headers(db, captured_mail):
    db.add(UserSettings(user_id="u1", email_mode="daily"))
    note = Notification(
        user_id="u1", kind="demo.k", title="Item", created_at=AT_HOUR - timedelta(hours=1)
    )
    db.add(note)
    await db.flush()
    db.add(Delivery(notification_id=note.id, user_id="u1", channel="email", status="digest"))
    await db.commit()

    runtime = FakeRuntime({"u1": "u1@example.com"})
    assert await run_digest(runtime, db, AT_HOUR) == 1
    (msg,) = captured_mail.messages
    assert msg.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    tok = _extract_token(msg.headers["List-Unsubscribe"])
    res = tokens.parse(runtime.signing_secret, tok)
    assert res.status is tokens.TokenStatus.VALID
    assert res.claims is not None
    assert (res.claims.tenant_id, res.claims.user_id, res.claims.scope) == (
        "default",
        "u1",
        constants.UNSUBSCRIBE_SCOPE_ALL,
    )


async def test_digest_email_omits_headers_without_https_origin(db, captured_mail):
    db.add(UserSettings(user_id="u1", email_mode="daily"))
    note = Notification(
        user_id="u1", kind="demo.k", title="Item", created_at=AT_HOUR - timedelta(hours=1)
    )
    db.add(note)
    await db.flush()
    db.add(Delivery(notification_id=note.id, user_id="u1", channel="email", status="digest"))
    await db.commit()

    runtime = FakeRuntime({"u1": "u1@example.com"}, public_base_url="")
    assert await run_digest(runtime, db, AT_HOUR) == 1
    (msg,) = captured_mail.messages
    assert "List-Unsubscribe" not in msg.headers
    assert "List-Unsubscribe-Post" not in msg.headers

    captured_mail.messages.clear()
    db.add(UserSettings(user_id="u2", email_mode="daily"))
    note2 = Notification(
        user_id="u2", kind="demo.k", title="Item", created_at=AT_HOUR - timedelta(hours=1)
    )
    db.add(note2)
    await db.flush()
    db.add(Delivery(notification_id=note2.id, user_id="u2", channel="email", status="digest"))
    await db.commit()

    runtime_http = FakeRuntime({"u2": "u2@example.com"}, public_base_url="http://app.example.com")
    assert await run_digest(runtime_http, db, AT_HOUR) == 1
    (msg2,) = captured_mail.messages
    assert "List-Unsubscribe" not in msg2.headers
    assert "List-Unsubscribe-Post" not in msg2.headers
