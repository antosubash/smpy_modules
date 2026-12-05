from __future__ import annotations

import uuid

import pytest
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.contracts import kinds, notify
from sm_notifications.contracts.kinds import NotificationKind, register_kind
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.models import Notification
from sm_realtime.contracts.testing import capture_broadcasts

from tests.web.support import as_user

URL = "/api/notifications"
A = as_user("user-a")
B = as_user("user-b")


@pytest.fixture(autouse=True)
def _inbox_kinds(monkeypatch):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind("demo.alpha", "demo.alpha.label"))


async def _seed(sf, user: str, count: int = 1, *, read: int = 0):
    ids: list[uuid.UUID] = []
    async with sf() as db:
        for i in range(count):
            note = Notification(user_id=user, kind="demo.alpha", title=f"{user} #{i}")
            db.add(note)
            ids.append(note.id)
        await db.flush()
        for note_id in ids[:read]:
            (await db.get(Notification, note_id)).read_at = utcnow()  # type: ignore[union-attr]
        await db.commit()
    return ids


async def test_list_shape_and_unread_filter(client, sf):
    await _seed(sf, "user-a", 3, read=1)
    body = (await client.get(URL, headers=A)).json()
    assert body["next_cursor"] is None
    assert len(body["items"]) == 3
    item = body["items"][0]
    assert set(item) == {"id", "kind", "title", "body", "link", "created_at", "read_at"}
    unread = (await client.get(URL, params={"unread": "true"}, headers=A)).json()
    assert len(unread["items"]) == 2
    assert all(i["read_at"] is None for i in unread["items"])


async def test_cursor_paginates_25_then_5(client, sf):
    await _seed(sf, "user-a", 30)
    first = (await client.get(URL, headers=A)).json()
    assert len(first["items"]) == 25
    assert first["next_cursor"]
    second = (await client.get(URL, params={"cursor": first["next_cursor"]}, headers=A)).json()
    assert len(second["items"]) == 5
    assert second["next_cursor"] is None
    ids = [i["id"] for i in first["items"] + second["items"]]
    assert len(set(ids)) == 30


async def test_bad_cursor_is_422(client):
    assert (await client.get(URL, params={"cursor": "zzz"}, headers=A)).status_code == 422


async def test_users_never_see_each_other(client, sf):
    a_ids = await _seed(sf, "user-a", 2)
    await _seed(sf, "user-b", 1)
    assert len((await client.get(URL, headers=B)).json()["items"]) == 1
    assert (await client.get(f"{URL}/unread-count", headers=B)).json() == {"unread": 1}
    assert (await client.get(f"{URL}/unread-count", headers=A)).json() == {"unread": 2}
    res = await client.post(f"{URL}/{a_ids[0]}/read", headers=B)
    assert res.status_code == 404
    assert (await client.get(f"{URL}/unread-count", headers=A)).json() == {"unread": 2}


@pytest.mark.unbound_tenant
async def test_other_tenants_row_is_invisible(client, sf):
    with tenant_scope("other"):
        other = await _seed(sf, "user-a", 2)
    with tenant_scope("default"):
        await _seed(sf, "user-a", 1)
    assert len((await client.get(URL, headers=A)).json()["items"]) == 1
    assert (await client.get(f"{URL}/unread-count", headers=A)).json() == {"unread": 1}
    assert (await client.post(f"{URL}/{other[0]}/read", headers=A)).status_code == 404
    assert (await client.post(f"{URL}/read-all", headers=A)).json() == {"updated": 1}
    with tenant_scope("other"):
        async with sf() as db:
            assert (await db.get(Notification, other[0])).read_at is None  # type: ignore[union-attr]


async def test_mark_read_is_idempotent_and_unknown_is_404(client, sf):
    (note_id,) = await _seed(sf, "user-a", 1)
    assert (await client.post(f"{URL}/{note_id}/read", headers=A)).status_code == 204
    assert (await client.post(f"{URL}/{note_id}/read", headers=A)).status_code == 204
    assert (await client.get(f"{URL}/unread-count", headers=A)).json() == {"unread": 0}
    assert (await client.post(f"{URL}/{uuid.uuid4()}/read", headers=A)).status_code == 404
    assert (await client.post(f"{URL}/not-a-uuid/read", headers=A)).status_code == 404


async def test_read_all_touches_only_the_callers_rows(client, sf):
    await _seed(sf, "user-a", 3, read=1)
    await _seed(sf, "user-b", 2)
    assert (await client.post(f"{URL}/read-all", headers=A)).json() == {"updated": 2}
    assert (await client.get(f"{URL}/unread-count", headers=A)).json() == {"unread": 0}
    assert (await client.get(f"{URL}/unread-count", headers=B)).json() == {"unread": 2}


async def test_auth_rules(client):
    assert (await client.get(URL)).status_code == 401
    token = as_user("user-a", token=True)
    assert (await client.get(f"{URL}/unread-count", headers=token)).status_code == 403
    assert (await client.post(f"{URL}/read-all", headers=token)).status_code == 403


async def test_writes_need_csrf(csrf_client, sf):
    await _seed(sf, "user-a", 1)
    assert (await csrf_client.post(f"{URL}/read-all", headers=A)).status_code == 403
    token = (await csrf_client.get("/token")).json()["token"]
    res = await csrf_client.post(f"{URL}/read-all", headers={**A, "X-CSRF-Token": token})
    assert res.json() == {"updated": 1}


async def test_notify_then_list(client, sf):
    async with sf() as db:
        await notify(db, recipients=["user-a"], kind="demo.alpha", title="Hello", link="/x")
        await db.commit()
    (item,) = (await client.get(URL, headers=A)).json()["items"]
    assert item["title"] == "Hello"
    assert item["link"] == "/x"


async def test_mark_read_broadcasts_once_and_only_on_change(client, sf):
    (note_id,) = await _seed(sf, "user-a", 1)
    with capture_broadcasts() as captured:
        assert (await client.post(f"{URL}/{note_id}/read", headers=A)).status_code == 204
        assert [m.key for m in captured.messages] == ["user-a"]
        captured.clear()
        assert (await client.post(f"{URL}/{note_id}/read", headers=A)).status_code == 204
        assert (await client.post(f"{URL}/{uuid.uuid4()}/read", headers=A)).status_code == 404
        assert captured.messages == []


async def test_read_all_broadcasts_only_when_something_changed(client, sf):
    await _seed(sf, "user-a", 2)
    with capture_broadcasts() as captured:
        assert (await client.post(f"{URL}/read-all", headers=A)).json() == {"updated": 2}
        assert [m.key for m in captured.messages] == ["user-a"]
        captured.clear()
        assert (await client.post(f"{URL}/read-all", headers=A)).json() == {"updated": 0}
        assert captured.messages == []
