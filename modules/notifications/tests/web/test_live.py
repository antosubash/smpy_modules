from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sm_notifications import live
from sm_notifications.contracts import kinds, notify
from sm_notifications.contracts.kinds import NotificationKind, register_kind
from sm_notifications.core import constants
from sm_realtime.contracts.testing import capture_broadcasts


@pytest.fixture(autouse=True)
def _live_kinds(monkeypatch):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind("demo.alpha", "demo.alpha.label"))


async def test_authorize_allows_only_the_own_key():
    me = SimpleNamespace(user_id="u1")
    assert await live.own_key(None, me, "u1") is True  # type: ignore[arg-type]
    assert await live.own_key(None, me, "u2") is False  # type: ignore[arg-type]
    assert await live.own_key(None, me, None) is False  # type: ignore[arg-type]
    anon = SimpleNamespace(user_id=None)
    assert await live.own_key(None, anon, "None") is False  # type: ignore[arg-type]


async def test_broadcast_once_per_user_after_commit(db):
    with capture_broadcasts() as captured:
        await notify(db, recipients=["u1", "u2", "u1"], kind="demo.alpha", title="t")
        assert captured.messages == []  # nothing before the commit
        await db.commit()
        # The capture hub is not a RealtimeHub, so ``broadcast_sync`` hands it the
        # message as a task on the running loop. aiosqlite's commit happens to yield
        # to the loop after the commit hook; asyncpg's does not, so let it run.
        await asyncio.sleep(0)
    messages = captured.for_channel(constants.CHANNEL_NAME)
    assert sorted(m.key for m in messages) == ["u1", "u2"]
    assert all(m.only == ("notifications",) for m in messages)
    assert all(m.exclude is None for m in messages)


async def test_rollback_means_no_broadcast(db):
    with capture_broadcasts() as captured:
        await notify(db, recipients=["u1"], kind="demo.alpha", title="t")
        await db.rollback()
    assert captured.messages == []


async def test_nobody_notified_means_no_broadcast(db):
    with capture_broadcasts() as captured:
        live.after_commit(db, [])
        await db.commit()
    assert captured.messages == []
