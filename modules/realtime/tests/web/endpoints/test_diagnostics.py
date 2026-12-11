from contextlib import asynccontextmanager

import httpx
from fastapi.templating import Jinja2Templates
from simple_module_hosting.auth.csrf import CSRF_HEADER, get_csrf_token
from simple_module_inertia import Inertia, InertiaConfig
from sm_realtime.contracts.testing import capture_broadcasts
from sm_realtime.core.constants import CHANNEL_DIAGNOSTICS, PERM_VIEW_DIAGNOSTICS
from tests.support.web import HOST, session_user, web_app

VIEW = "/admin/realtime/"
TEST = "/api/realtime/test"
STATS = "/api/realtime/stats"
INERTIA = {"X-Inertia": "true", "X-Inertia-Version": "1.0"}


@asynccontextmanager
async def diagnostics_client(*, allowed=True):
    permissions = (PERM_VIEW_DIAGNOSTICS,) if allowed else ()
    async with web_app(user=session_user(), permissions=permissions) as app:
        config = InertiaConfig(templates=Jinja2Templates(directory="."))
        app.state.inertia_dependency = lambda request, _: Inertia(request, config)
        session = {}

        @app.middleware("http")
        async def attach_session(request, call_next):
            request.scope["session"] = session
            get_csrf_token(request)
            return await call_next(request)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=HOST
        ) as client:
            yield client, session


async def test_test_endpoint_requires_permission_and_csrf():
    async with diagnostics_client(allowed=False) as (client, session):
        assert (await client.get(VIEW, headers=INERTIA)).status_code == 403
        assert (await client.get(STATS)).status_code == 403
        headers = {CSRF_HEADER: next(iter(session.values()))}
        assert (await client.post(TEST, headers=headers)).status_code == 403

    async with diagnostics_client() as (client, _):
        response = await client.post(TEST)
        assert response.status_code == 403
        assert "CSRF" in response.json()["detail"]


async def test_test_endpoint_broadcasts():
    async with diagnostics_client() as (client, session):
        with capture_broadcasts() as fake:
            await client.get(STATS)
            headers = {CSRF_HEADER: next(iter(session.values())), "X-SM-Realtime-Stream": "a" * 32}
            assert (await client.post(TEST, headers=headers)).json() == {"pings": 1}
            assert (await client.post(TEST, headers=headers)).json() == {"pings": 2}
            messages = fake.for_channel(CHANNEL_DIAGNOSTICS)
            assert len(messages) == 2
            assert all(
                m.only == ("pings", "stats") and m.tenant == "t1" and m.exclude is None
                for m in messages
            )


async def test_view_props():
    async with diagnostics_client() as (client, session):
        response = await client.get(VIEW, headers=INERTIA)
        assert response.status_code == 200
        page = response.json()
        assert page["component"] == "realtime/Diagnostics"
        assert page["props"]["pings"] == 0
        stats = page["props"]["stats"]
        assert stats == {
            "streams": 0,
            "mine": 0,
            "by_channel": {},
            "transport": "in-process",
            "caps": {"per_user": 5, "per_tenant": 500, "per_ip": 20},
        }
        assert (await client.get(STATS)).json() == stats

        await client.post(TEST, headers={CSRF_HEADER: next(iter(session.values()))})
        partial = await client.get(
            VIEW,
            headers={
                **INERTIA,
                "X-Inertia-Partial-Component": page["component"],
                "X-Inertia-Partial-Data": "pings,stats",
            },
        )
        assert partial.json()["props"]["pings"] == 1
        assert partial.json()["props"]["stats"] == stats
