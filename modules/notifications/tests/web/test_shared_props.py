from __future__ import annotations

from types import SimpleNamespace

from sm_notifications.web.shared_props import notifications_shared_props

from tests.web.support import seed


class _App:
    def __init__(self, db_state):
        self.state = SimpleNamespace(sm=SimpleNamespace(db=db_state))


def _request(db_state, user):
    return SimpleNamespace(
        app=_App(db_state), state=SimpleNamespace(user=user, resolved_permissions=set())
    )


async def test_unread_for_a_session_user(db_state, sf):
    await seed(sf, "u1", 3)
    await seed(sf, "u2", 5)
    user = SimpleNamespace(id="u1", roles=[], scopes=None)
    props = notifications_shared_props(_request(db_state, user))
    assert callable(props["notifications"])
    assert await props["notifications"]() == {"unread": 3}


async def test_shared_prop_is_lazy_until_resolved():
    called = False

    class _SpyDb:
        def session_factory(self):
            nonlocal called
            called = True
            raise AssertionError("should not be called eagerly")

    user = SimpleNamespace(id="u1", roles=[], scopes=None)
    props = notifications_shared_props(_request(_SpyDb(), user))
    assert "notifications" in props and callable(props["notifications"])
    assert called is False


async def test_absent_for_anonymous_and_tokens(db_state, sf):
    await seed(sf, "u1", 3)
    assert notifications_shared_props(_request(db_state, None)) == {}
    token = SimpleNamespace(id="u1", roles=[], scopes=["read"])
    assert notifications_shared_props(_request(db_state, token)) == {}


class _Broken:
    def session_factory(self):
        raise RuntimeError("no such table: secret detail")


async def test_any_failure_is_logged_by_class_and_gives_nothing(caplog):
    user = SimpleNamespace(id="u1", roles=[], scopes=None)
    props = notifications_shared_props(_request(_Broken(), user))
    assert await props["notifications"]() is None
    assert "RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


async def test_a_tenant_failure_gives_nothing(db_state, monkeypatch):
    from sm_notifications.web import shared_props

    def refuse(request):
        raise LookupError("tenant isolation")

    monkeypatch.setattr(shared_props, "resolve_admin", refuse)
    user = SimpleNamespace(id="u1", roles=[], scopes=None)
    assert notifications_shared_props(_request(db_state, user)) == {}
