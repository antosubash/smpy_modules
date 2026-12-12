from __future__ import annotations

from sm_notifications.core.constants import QUEUE, TASK_DELIVER
from sm_notifications.delivery.kick import kick_after_commit
from sm_notifications.models import Notification


async def _write(db):
    db.add(Notification(user_id="u", kind="demo.k", title="t"))
    await db.flush()


async def test_kicks_once_on_commit(db, captured_tasks):
    await _write(db)
    kick_after_commit(db)
    kick_after_commit(db)
    assert captured_tasks.calls == []  # nothing before the commit
    await db.commit()
    (call,) = captured_tasks.calls
    assert call.name == TASK_DELIVER
    assert call.options.get("queue") == QUEUE


async def test_each_transaction_kicks_again(db, captured_tasks):
    for _ in range(2):
        await _write(db)
        kick_after_commit(db)
        await db.commit()
    assert [c.name for c in captured_tasks.calls] == [TASK_DELIVER, TASK_DELIVER]


async def test_no_kick_on_rollback(db, captured_tasks):
    await _write(db)
    kick_after_commit(db)
    await db.rollback()
    await _write(db)
    await db.commit()
    assert captured_tasks.calls == []


async def test_notify_kicks_once_per_commit(db, captured_tasks, monkeypatch):
    from sm_notifications.contracts import kinds, notify
    from sm_notifications.contracts.kinds import NotificationKind, register_kind

    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind("demo.k", "demo.k"))
    register_kind(NotificationKind("demo.inbox", "demo.inbox", frozenset({"in_app"})))
    await notify(db, recipients=["a", "b"], kind="demo.k", title="t")
    await notify(db, recipients=["c"], kind="demo.k", title="t")
    await notify(db, recipients=["d"], kind="demo.inbox", title="t")
    await db.commit()
    assert [c.name for c in captured_tasks.calls] == [TASK_DELIVER]
    await notify(db, recipients=["d"], kind="demo.inbox", title="t")  # no email row
    await db.commit()
    assert len(captured_tasks.calls) == 1


async def test_nested_savepoints_kick_once_on_outer_commit(db, captured_tasks):
    async with db.begin_nested():
        await _write(db)
        kick_after_commit(db)
    async with db.begin_nested():
        await _write(db)
        kick_after_commit(db)
    assert captured_tasks.calls == []
    await db.commit()
    assert [c.name for c in captured_tasks.calls] == [TASK_DELIVER]


async def test_rolled_back_savepoint_does_not_suppress_later_kick(db, captured_tasks):
    try:
        async with db.begin_nested():
            await _write(db)
            kick_after_commit(db)
            raise RuntimeError("abort savepoint")
    except RuntimeError:
        pass
    await _write(db)
    kick_after_commit(db)
    await db.commit()
    assert [c.name for c in captured_tasks.calls] == [TASK_DELIVER]


async def test_unrelated_savepoint_rollback_does_not_duplicate_outer_kick(db, captured_tasks):
    await _write(db)
    kick_after_commit(db)
    try:
        async with db.begin_nested():
            await _write(db)
            raise RuntimeError("abort unrelated savepoint")
    except RuntimeError:
        pass
    await _write(db)
    kick_after_commit(db)
    await db.commit()
    assert [c.name for c in captured_tasks.calls] == [TASK_DELIVER]


async def test_sibling_savepoint_rollback_does_not_duplicate_released_kick(db, captured_tasks):
    async with db.begin_nested():
        await _write(db)
        kick_after_commit(db)
    try:
        async with db.begin_nested():
            await _write(db)
            raise RuntimeError("abort sibling savepoint")
    except RuntimeError:
        pass
    await _write(db)
    kick_after_commit(db)
    await db.commit()
    assert [c.name for c in captured_tasks.calls] == [TASK_DELIVER]
