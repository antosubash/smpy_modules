from __future__ import annotations

from sm_notifications.models import Notification

from tests.web.support import as_user

A = as_user("user-a")


async def test_inbox_page_props(client, sf):
    async with sf() as db:
        db.add(Notification(user_id="user-a", kind="k", title="Mine"))
        db.add(Notification(user_id="user-b", kind="k", title="Theirs"))
        await db.commit()
    res = await client.get("/notifications/", headers=A)
    assert res.status_code == 200
    body = res.json()
    assert body["component"] == "Notifications/Inbox"
    props = body["props"]
    assert props["user_id"] == "user-a"
    assert props["unread"] == 1
    assert [i["title"] for i in props["notifications"]["items"]] == ["Mine"]
    assert props["notifications"]["next_cursor"] is None


async def test_preferences_page(client):
    body = (await client.get("/notifications/preferences", headers=A)).json()
    assert body["component"] == "Notifications/Preferences"


async def test_pages_need_a_session_user(client):
    assert (await client.get("/notifications/")).status_code == 401
    token = as_user("user-a", token=True)
    assert (await client.get("/notifications/", headers=token)).status_code == 403
