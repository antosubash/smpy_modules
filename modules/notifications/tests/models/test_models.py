"""The notifications tables: keys, uniqueness, cascade and tenancy."""

from __future__ import annotations

import pytest
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.core import constants as c
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.models import Delivery, Notification, Preference, UserSettings
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError


def _note(**kw) -> Notification:
    return Notification(user_id=kw.pop("user_id", "u1"), kind="demo.kind", title="Hi", **kw)


async def test_insert_stamps_tenant_and_defaults(db):
    note = _note(body="b", link="/x")
    db.add(note)
    await db.flush()
    assert note.tenant_id == "default"
    assert note.read_at is None
    assert note.created_at.tzinfo is not None
    db.add(Delivery(notification_id=note.id, user_id="u1", channel=c.CHANNEL_EMAIL))
    db.add(UserSettings(user_id="u1"))
    db.add(Preference(user_id="u1", kind="demo.kind", channel=c.CHANNEL_EMAIL, enabled=False))
    await db.commit()
    delivery = (await db.execute(select(Delivery))).scalar_one()
    assert (delivery.status, delivery.attempts) == (c.STATUS_PENDING, 0)
    assert delivery.next_attempt_at.tzinfo is not None
    assert delivery.tenant_id == "default"
    settings = (await db.execute(select(UserSettings))).scalar_one()
    assert settings.email_mode == c.EMAIL_MODE_IMMEDIATE


async def test_duplicate_dedupe_key_raises(db):
    db.add(_note(dedupe_key="k"))
    await db.flush()
    db.add(_note(dedupe_key="k"))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_null_dedupe_keys_never_collide(db):
    db.add(_note())
    db.add(_note())
    await db.flush()


async def test_dedupe_key_scoped_per_user(db):
    db.add(_note(dedupe_key="k"))
    db.add(_note(dedupe_key="k", user_id="u2"))
    await db.flush()


@pytest.mark.unbound_tenant
async def test_same_dedupe_key_in_another_tenant_allowed(db_state):
    for tenant in ("t1", "t2"):
        with tenant_scope(tenant):
            async with db_state.session_factory() as session:
                session.add(_note(dedupe_key="k"))
                await session.commit()


async def test_delivery_notification_channel_unique(db):
    note = _note()
    db.add(note)
    await db.flush()
    for _ in range(2):
        db.add(Delivery(notification_id=note.id, user_id="u1", channel=c.CHANNEL_EMAIL))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_delivery_other_channel_allowed(db):
    note = _note()
    db.add(note)
    await db.flush()
    for channel in (c.CHANNEL_EMAIL, "push"):
        db.add(Delivery(notification_id=note.id, user_id="u1", channel=channel))
    await db.flush()


async def test_deleting_notification_cascades_to_deliveries(db):
    note = _note()
    db.add(note)
    await db.flush()
    db.add(Delivery(notification_id=note.id, user_id="u1", channel=c.CHANNEL_EMAIL))
    await db.commit()
    await db.delete(note)
    await db.commit()
    assert (await db.execute(select(Delivery))).first() is None


async def test_preference_and_settings_unique(db):
    db.add(Preference(user_id="u1", kind="k", channel="email"))
    await db.flush()
    db.add(Preference(user_id="u1", kind="k", channel="email"))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()
    db.add(UserSettings(user_id="u1", last_digest_at=utcnow()))
    await db.flush()
    db.add(UserSettings(user_id="u1"))
    with pytest.raises(IntegrityError):
        await db.flush()


def test_cap_query_index():
    """The hourly cap and the delete-by-user filter on these columns, in this order."""
    by_name = {ix.name: [col.name for col in ix.columns] for ix in Delivery.__table__.indexes}
    assert by_name["ix_notifications_delivery_user_sent"] == [
        "tenant_id",
        "user_id",
        "status",
        "sent_at",
    ]
