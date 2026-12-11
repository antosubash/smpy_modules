from __future__ import annotations

import copy

from tests.web.support import as_user

URL = "/api/notifications/preferences"
A = as_user("user-a")
B = as_user("user-b")


def _by_key(body: dict) -> dict:
    return {k["key"]: k for k in body["kinds"]}


async def test_get_defaults(client):
    res = await client.get(URL, headers=A)
    assert res.status_code == 200
    body = res.json()
    assert body["email_mode"] == "immediate"
    assert body["email_available"] is True
    kinds = _by_key(body)
    assert kinds["demo.alpha"] == {
        "key": "demo.alpha",
        "label_key": "demo.alpha.label",
        "label": "",
        "module": "demo",
        "channels": {"in_app": True, "email": True},
    }
    assert kinds["other.beta"]["module"] == "other"
    assert kinds["other.beta"]["channels"] == {"in_app": True, "email": False}


async def test_put_persists_and_round_trips(client):
    body = (await client.get(URL, headers=A)).json()
    body["email_mode"] = "daily"
    _by_key(body)["demo.alpha"]["channels"]["email"] = False
    _by_key(body)["other.beta"]["channels"]["email"] = True
    res = await client.put(URL, json=body, headers=A)
    assert res.status_code == 200
    assert res.json() == body
    assert (await client.get(URL, headers=A)).json() == body
    # a second PUT updates rows in place
    _by_key(body)["demo.alpha"]["channels"]["email"] = True
    assert (await client.put(URL, json=body, headers=A)).json() == body
    assert (await client.get(URL, headers=A)).json() == body


async def test_in_app_off_turns_email_off(client):
    """notify() writes nothing for a kind whose in-app channel is off, so email
    cannot stay on for it: the PUT stores ``email=false`` and says so."""
    body = (await client.get(URL, headers=A)).json()
    _by_key(body)["demo.alpha"]["channels"] = {"in_app": False, "email": True}
    res = await client.put(URL, json=body, headers=A)
    assert res.status_code == 200
    assert _by_key(res.json())["demo.alpha"]["channels"] == {"in_app": False, "email": False}
    got = (await client.get(URL, headers=A)).json()
    assert _by_key(got)["demo.alpha"]["channels"] == {"in_app": False, "email": False}


async def test_unknown_kind_channel_and_mode_are_422(client):
    good = (await client.get(URL, headers=A)).json()
    bad_kind = copy.deepcopy(good)
    bad_kind["kinds"].append(
        {
            "key": "nope.x",
            "label_key": "x",
            "module": "nope",
            "channels": {"in_app": True, "email": True},
        }
    )
    bad_channel = copy.deepcopy(good)
    bad_channel["kinds"][0]["channels"]["sms"] = True
    bad_mode = {**good, "email_mode": "hourly"}
    for payload in (bad_kind, bad_channel, bad_mode):
        assert (await client.put(URL, json=payload, headers=A)).status_code == 422
    assert (await client.get(URL, headers=A)).json() == good


async def test_anonymous_is_401(client):
    assert (await client.get(URL)).status_code == 401


async def test_token_principal_is_403(client):
    headers = as_user("user-a", token=True)
    assert (await client.get(URL, headers=headers)).status_code == 403
    assert (await client.put(URL, json={}, headers=headers)).status_code == 403


async def test_put_requires_csrf(csrf_client):
    body = (await csrf_client.get(URL, headers=A)).json()
    assert (await csrf_client.put(URL, json=body, headers=A)).status_code == 403
    token = (await csrf_client.get("/token")).json()["token"]
    res = await csrf_client.put(URL, json=body, headers={**A, "X-CSRF-Token": token})
    assert res.status_code == 200


async def test_users_are_isolated(client):
    body = (await client.get(URL, headers=B)).json()
    body["email_mode"] = "off"
    _by_key(body)["demo.alpha"]["channels"]["in_app"] = False
    await client.put(URL, json=body, headers=B)
    a = (await client.get(URL, headers=A)).json()
    assert a["email_mode"] == "immediate"
    assert _by_key(a)["demo.alpha"]["channels"]["in_app"] is True


async def test_read_preferences_has_no_n_plus_one(sf, monkeypatch):
    from sm_notifications.contracts import kinds
    from sm_notifications.contracts.kinds import NotificationKind, register_kind
    from sm_notifications.core.tenancy import tenant_scope
    from sm_notifications.preferences import service
    from sqlalchemy import event

    monkeypatch.setattr(kinds, "_REGISTRY", {})
    for i in range(10):
        register_kind(NotificationKind(f"demo.k{i}", f"demo.k{i}"))
    selects = 0
    with tenant_scope("default"):
        async with sf() as db:
            sync_engine = db.bind.sync_engine

            def count_selects(_conn, _cursor, statement, *_args):
                nonlocal selects
                if statement.lstrip().upper().startswith("SELECT"):
                    selects += 1

            event.listen(sync_engine, "before_cursor_execute", count_selects)
            try:
                data = await service.read(db, "u1")
            finally:
                event.remove(sync_engine, "before_cursor_execute", count_selects)
    assert len(data["kinds"]) == 10
    assert selects == 2  # one for UserSettings, one for all Preferences


async def test_write_preferences_upsert_preserves_last_digest_at(sf):
    from simple_module_core.runtime.datetimes import utcnow
    from sm_notifications.core.tenancy import tenant_scope
    from sm_notifications.models import UserSettings
    from sm_notifications.preferences import service
    from sqlalchemy import select
    from sqlmodel import col

    stamp = utcnow()
    with tenant_scope("default"):
        async with sf() as db:
            db.add(UserSettings(user_id="u1", email_mode="immediate", last_digest_at=stamp))
            await db.commit()
        async with sf() as db:
            await service.write(db, "u1", "daily", {"demo.alpha": {"in_app": True, "email": False}})
            await service.write(db, "u1", "off", {"demo.alpha": {"in_app": True, "email": True}})
            await db.commit()
        async with sf() as db:
            row = (
                await db.execute(select(UserSettings).where(col(UserSettings.user_id) == "u1"))
            ).scalar_one()
            assert row.email_mode == "off"
            assert row.last_digest_at == stamp
