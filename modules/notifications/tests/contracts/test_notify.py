from __future__ import annotations

import importlib

import pytest
from sm_notifications.contracts import kinds, notify, unread_count
from sm_notifications.contracts.kinds import NotificationKind, register_kind
from sm_notifications.core import settings as st
from sm_notifications.core.tenancy import TenantUnbound
from sm_notifications.models import Delivery, Notification, Preference, UserSettings
from sqlalchemy import select

KIND = "demo.k"
# ``contracts.notify`` is also the function's name in the package: fetch the module.
notify_module = importlib.import_module("sm_notifications.contracts.notify")


@pytest.fixture(autouse=True)
def _kinds(monkeypatch):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind(KIND, "demo.k"))
    register_kind(NotificationKind("demo.urgent", "demo.urgent", digestible=False))


async def _deliveries(db):
    rows = (await db.execute(select(Delivery))).scalars().all()
    return {(r.user_id, r.channel): r.status for r in rows}


async def test_writes_inbox_and_email_rows(db):
    ids = await notify(db, recipients=["u1", "u2"], kind=KIND, title="Hi", body="b", link="/x")
    await db.commit()
    assert len(ids) == 2
    assert len((await db.execute(select(Notification))).scalars().all()) == 2
    assert await _deliveries(db) == {("u1", "email"): "pending", ("u2", "email"): "pending"}


async def test_unknown_kind(db):
    with pytest.raises(KeyError):
        await notify(db, recipients=["u1"], kind="nope", title="t")


async def test_limits(db):
    with pytest.raises(ValueError):
        await notify(db, recipients=[f"u{i}" for i in range(501)], kind=KIND, title="t")
    with pytest.raises(ValueError):
        await notify(db, recipients=["u1"], kind=KIND, title="x" * 201)
    with pytest.raises(ValueError):
        await notify(db, recipients=["u1"], kind=KIND, title="t", link="//evil.com")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"dedupe_key": "k" * 129},
        {"recipients": ["u" * 256]},
        {"recipients": [""]},
        {"title": ""},
        {"body": "b" * 2001},
        {"link": "/" + "a" * 2000},
        {"title": "a\0b"},
        {"body": "a\0b"},
    ],
)
async def test_more_limits(db, kwargs):
    call = {"recipients": ["u1"], "kind": KIND, "title": "t", **kwargs}
    with pytest.raises(ValueError):
        await notify(db, **call)
    assert await notify(db, recipients=["u" * 255], kind=KIND, title="t", dedupe_key="k" * 128)


async def test_limits_hold_at_the_limit(db):
    assert await notify(db, recipients=["u1"], kind=KIND, title="x" * 200, body="b" * 2000)
    ids = await notify(db, recipients=[f"r{i}" for i in range(500)], kind=KIND, title="t")
    assert len(ids) == 500


async def test_a_concurrent_dedupe_insert_is_a_no_op(db, monkeypatch):
    """Another transaction inserted the same key between the pre-query and the insert."""
    await notify(db, recipients=["u1"], kind=KIND, title="t", dedupe_key="k")
    await db.commit()
    real = notify_module._already_notified
    calls = []

    async def blind_once(*args, **kwargs):
        calls.append(1)
        return set() if len(calls) == 1 else await real(*args, **kwargs)

    monkeypatch.setattr(notify_module, "_already_notified", blind_once)
    again = await notify(db, recipients=["u1", "u2"], kind=KIND, title="t", dedupe_key="k")
    await db.commit()
    assert len(again) == 1
    rows = (await db.execute(select(Notification))).scalars().all()
    assert sorted(r.user_id for r in rows) == ["u1", "u2"]
    assert sorted(u for u, _ in await _deliveries(db)) == ["u1", "u2"]


@pytest.mark.unbound_tenant
async def test_unbound_tenant(db):
    with pytest.raises(TenantUnbound):
        await notify(db, recipients=["u1"], kind=KIND, title="t")


async def test_dedupe(db):
    first = await notify(db, recipients=["u1"], kind=KIND, title="t", dedupe_key="k")
    await db.commit()
    again = await notify(db, recipients=["u1", "u2"], kind=KIND, title="t", dedupe_key="k")
    await db.commit()
    assert len(first) == 1
    assert len(again) == 1
    assert len((await db.execute(select(Notification))).scalars().all()) == 2


async def test_email_modes(db):
    db.add(UserSettings(user_id="daily", email_mode="daily"))
    db.add(UserSettings(user_id="off", email_mode="off"))
    await db.flush()
    users = ["imm", "daily", "off"]
    await notify(db, recipients=users, kind=KIND, title="t")
    await notify(db, recipients=users, kind="demo.urgent", title="t")
    await db.commit()
    rows = (await db.execute(select(Delivery))).scalars().all()
    got = sorted((r.user_id, r.status) for r in rows)
    assert got == [
        ("daily", "digest"),
        ("daily", "pending"),
        ("imm", "pending"),
        ("imm", "pending"),
    ]


async def test_preference_off_for_email(db):
    db.add(Preference(user_id="u1", kind=KIND, channel="email", enabled=False))
    await db.flush()
    await notify(db, recipients=["u1"], kind=KIND, title="t")
    await db.commit()
    assert len((await db.execute(select(Notification))).scalars().all()) == 1
    assert await _deliveries(db) == {}


async def test_in_app_off_means_no_rows(db):
    db.add(Preference(user_id="u1", kind=KIND, channel="in_app", enabled=False))
    await db.flush()
    assert await notify(db, recipients=["u1"], kind=KIND, title="t") == []
    await db.commit()
    assert (await db.execute(select(Notification))).scalars().all() == []
    assert await _deliveries(db) == {}


async def test_email_disabled_in_settings(db):
    st.install(st.NotificationsServices(settings=st.NotificationsSettings(email_enabled=False)))
    try:
        await notify(db, recipients=["u1"], kind=KIND, title="t")
        await db.commit()
    finally:
        st.reset()
    assert len((await db.execute(select(Notification))).scalars().all()) == 1
    assert await _deliveries(db) == {}


async def test_unread_count_caps(db):
    await notify(db, recipients=["u1"], kind=KIND, title="t")
    await notify(db, recipients=["other"], kind=KIND, title="t")
    await db.commit()
    assert await unread_count(db, "u1") == 1
    for i in range(120):
        await notify(db, recipients=["u1"], kind=KIND, title=f"t{i}")
    await db.commit()
    assert await unread_count(db, "u1") == 99
    assert await unread_count(db, "u1", cap=5) == 5


async def test_absolute_link_needs_the_installed_origin(db):
    st.install(
        st.NotificationsServices(
            settings=st.NotificationsSettings(), public_origin="https://app.example"
        )
    )
    try:
        ids = await notify(
            db, recipients=["u1"], kind=KIND, title="t", link="https://app.example/x"
        )
        assert len(ids) == 1
        with pytest.raises(ValueError):
            await notify(db, recipients=["u1"], kind=KIND, title="t", link="https://evil.example/x")
    finally:
        st.reset()


async def test_uuid_shaped_recipients_are_stored_canonical_and_dedupe(db):
    import uuid

    uid = uuid.uuid4()
    canonical = str(uid)
    for form in (uid.hex, canonical.upper()):
        ids = await notify(db, recipients=[form], kind=KIND, title="Hi", dedupe_key="k1")
        assert len(ids) == (1 if form == uid.hex else 0)
    await db.commit()
    rows = (await db.execute(select(Notification))).scalars().all()
    assert [r.user_id for r in rows] == [canonical]
    again = await notify(
        db, recipients=[canonical, uid.hex], kind=KIND, title="Hi", dedupe_key="k1"
    )
    assert again == []


async def test_non_uuid_recipients_are_unchanged(db):
    await notify(db, recipients=["User-ABC"], kind=KIND, title="Hi")
    await db.commit()
    rows = (await db.execute(select(Notification))).scalars().all()
    assert [r.user_id for r in rows] == ["User-ABC"]
