from __future__ import annotations

from types import SimpleNamespace

from sm_notifications.models import Notification
from sm_notifications.web.shared_props import notifications_shared_props


class _App:
    def __init__(self, db_state):
        self.state = SimpleNamespace(sm=SimpleNamespace(db=db_state))


def _request(db_state, user):
    return SimpleNamespace(
        app=_App(db_state), state=SimpleNamespace(user=user, resolved_permissions=set())
    )


async def _seed(sf, user, count):
    async with sf() as db:
        for i in range(count):
            db.add(Notification(user_id=user, kind="k", title=f"t{i}"))
        await db.commit()


async def test_unread_for_a_session_user(db_state, sf):
    await _seed(sf, "u1", 3)
    await _seed(sf, "u2", 5)
    user = SimpleNamespace(id="u1", roles=[], scopes=None)
    assert await notifications_shared_props(_request(db_state, user)) == {
        "notifications": {"unread": 3}
    }


async def test_absent_for_anonymous_and_tokens(db_state, sf):
    await _seed(sf, "u1", 3)
    assert await notifications_shared_props(_request(db_state, None)) == {}
    token = SimpleNamespace(id="u1", roles=[], scopes=["read"])
    assert await notifications_shared_props(_request(db_state, token)) == {}


class _Broken:
    def session_factory(self):
        raise RuntimeError("no such table: secret detail")


async def test_any_failure_is_logged_by_class_and_gives_nothing(caplog):
    user = SimpleNamespace(id="u1", roles=[], scopes=None)
    assert await notifications_shared_props(_request(_Broken(), user)) == {}
    assert "RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


async def test_a_tenant_failure_gives_nothing(db_state, monkeypatch):
    from sm_notifications.web import shared_props

    def refuse(request):
        raise LookupError("tenant isolation")

    monkeypatch.setattr(shared_props, "resolve_admin", refuse)
    user = SimpleNamespace(id="u1", roles=[], scopes=None)
    assert await notifications_shared_props(_request(db_state, user)) == {}
