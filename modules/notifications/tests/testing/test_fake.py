from __future__ import annotations

import pytest
from sm_notifications.contracts import kinds, notify
from sm_notifications.contracts.kinds import NotificationKind, register_kind
from sm_notifications.models import Notification
from sqlalchemy import select


@pytest.fixture(autouse=True)
def _kinds(monkeypatch):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind("demo.k", "demo.k"))


async def test_records_calls_and_still_writes(db, captured_notifications):
    await notify(db, recipients=["u1", "u2"], kind="demo.k", title="Hi", body="b", link="/x")
    await db.commit()
    assert [(c.user_id, c.kind, c.title, c.body, c.link) for c in captured_notifications.items] == [
        ("u1", "demo.k", "Hi", "b", "/x"),
        ("u2", "demo.k", "Hi", "b", "/x"),
    ]
    assert [c.user_id for c in captured_notifications.for_user("u2")] == ["u2"]
    assert len((await db.execute(select(Notification))).scalars().all()) == 2
