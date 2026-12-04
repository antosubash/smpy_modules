"""Integration tests for ``/api/ai/threads`` CRUD, scope auth, and tenant isolation."""

from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel
from sm_ai.contracts import AgentDefinition, register_agent

from tests.support.agent_api_app import agent_api_app, user_headers


def _make_agent(
    agent_id: str = "demo.chat",
    *,
    required_roles: tuple[str, ...] = (),
    authorize_scope=None,
) -> AgentDefinition[None]:
    return AgentDefinition(
        id=agent_id,
        title="Demo Chat",
        agent=Agent(model=TestModel(custom_output_text="hello")),
        deps_factory=lambda _ctx: None,
        required_roles=required_roles,
        authorize_scope=authorize_scope,
    )


async def test_thread_crud_filters_and_pagination():
    async with agent_api_app() as (app, client):
        register_agent(app, _make_agent("a1"))
        register_agent(app, _make_agent("a2"))
        h = user_headers("u1", tenant="t1")

        r1 = await client.post(
            "/api/ai/threads",
            json={"agent_id": "a1", "scope_type": "campaign", "scope_id": "10", "title": "First"},
            headers=h,
        )
        assert r1.status_code == 201
        t1_id = r1.json()["id"]
        assert r1.json()["status"] == "idle"

        r2 = await client.post(
            "/api/ai/threads",
            json={"agent_id": "a2", "scope_type": "campaign", "scope_id": "20", "title": "Second"},
            headers=h,
        )
        assert r2.status_code == 201
        t2_id = r2.json()["id"]

        # Filter by agent_id
        res = await client.get("/api/ai/threads?agent_id=a1", headers=h)
        assert res.status_code == 200
        assert [t["id"] for t in res.json()["threads"]] == [t1_id]

        # Filter by scope_type + scope_id
        res = await client.get("/api/ai/threads?scope_type=campaign&scope_id=20", headers=h)
        assert [t["id"] for t in res.json()["threads"]] == [t2_id]

        # Pagination
        page1 = await client.get("/api/ai/threads?limit=1&offset=0", headers=h)
        page2 = await client.get("/api/ai/threads?limit=1&offset=1", headers=h)
        assert len(page1.json()["threads"]) == 1
        assert len(page2.json()["threads"]) == 1
        assert page1.json()["threads"][0]["id"] != page2.json()["threads"][0]["id"]

        # Detail
        detail = await client.get(f"/api/ai/threads/{t1_id}", headers=h)
        assert detail.status_code == 200
        body = detail.json()
        assert body["id"] == t1_id
        assert body["messages"] == []
        assert body["pending_approvals"] == []
        assert body["usage"] == {"input_tokens": 0, "output_tokens": 0, "requests": 0}

        # Hard delete
        deleted = await client.delete(f"/api/ai/threads/{t1_id}", headers=h)
        assert deleted.status_code == 204
        assert (await client.get(f"/api/ai/threads/{t1_id}", headers=h)).status_code == 404
        assert (await client.delete(f"/api/ai/threads/{t1_id}", headers=h)).status_code == 404


async def test_thread_scope_authorization_enforced_on_create_and_access():
    allowed_scopes = {("campaign", "42")}

    async def _auth_scope(_ctx, scope_type, scope_id) -> bool:
        return (scope_type, scope_id) in allowed_scopes

    async with agent_api_app() as (app, client):
        register_agent(app, _make_agent("scoped", authorize_scope=_auth_scope))
        h = user_headers("u1", tenant="t1")

        denied = await client.post(
            "/api/ai/threads",
            json={"agent_id": "scoped", "scope_type": "campaign", "scope_id": "99"},
            headers=h,
        )
        assert denied.status_code == 403

        ok = await client.post(
            "/api/ai/threads",
            json={"agent_id": "scoped", "scope_type": "campaign", "scope_id": "42"},
            headers=h,
        )
        assert ok.status_code == 201
        tid = ok.json()["id"]

        # Revoke scope access -> GET must now fail with 403
        allowed_scopes.clear()
        assert (await client.get(f"/api/ai/threads/{tid}", headers=h)).status_code == 403


async def test_thread_cross_tenant_and_cross_user_isolation():
    async with agent_api_app() as (app, client):
        register_agent(app, _make_agent("demo"))
        t1_u1 = user_headers("u1", tenant="t1")
        t1_u2 = user_headers("u2", tenant="t1")
        t2_u1 = user_headers("u1", tenant="t2")

        created = await client.post("/api/ai/threads", json={"agent_id": "demo"}, headers=t1_u1)
        assert created.status_code == 201
        tid = created.json()["id"]

        # Different user in same tenant cannot see or delete
        assert (await client.get("/api/ai/threads", headers=t1_u2)).json()["threads"] == []
        assert (await client.get(f"/api/ai/threads/{tid}", headers=t1_u2)).status_code == 404
        assert (await client.delete(f"/api/ai/threads/{tid}", headers=t1_u2)).status_code == 404

        # Same user_id in a different tenant cannot see, read, cancel, or delete
        assert (await client.get("/api/ai/threads", headers=t2_u1)).json()["threads"] == []
        assert (await client.get(f"/api/ai/threads/{tid}", headers=t2_u1)).status_code == 404
        cancel_res = await client.post(f"/api/ai/threads/{tid}/cancel", headers=t2_u1)
        assert cancel_res.status_code == 404
        assert (await client.delete(f"/api/ai/threads/{tid}", headers=t2_u1)).status_code == 404


async def test_thread_rename_validation_and_authorization():
    async with agent_api_app() as (app, client):
        register_agent(app, _make_agent("demo"))
        u1 = user_headers("u1", tenant="t1")
        u2 = user_headers("u2", tenant="t1")
        t2_u1 = user_headers("u1", tenant="t2")

        created = await client.post(
            "/api/ai/threads", json={"agent_id": "demo", "title": "Original"}, headers=u1
        )
        assert created.status_code == 201
        tid = created.json()["id"]

        # Happy path (strips surrounding whitespace)
        renamed = await client.patch(
            f"/api/ai/threads/{tid}", json={"title": "  Renamed Thread  "}, headers=u1
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Renamed Thread"
        assert renamed.json()["id"] == tid

        # Persisted on GET
        fetched = await client.get(f"/api/ai/threads/{tid}", headers=u1)
        assert fetched.status_code == 200
        assert fetched.json()["title"] == "Renamed Thread"

        # Blank or whitespace-only title -> 422
        assert (
            await client.patch(f"/api/ai/threads/{tid}", json={"title": ""}, headers=u1)
        ).status_code == 422
        assert (
            await client.patch(f"/api/ai/threads/{tid}", json={"title": "   "}, headers=u1)
        ).status_code == 422

        # Other user, other tenant, or nonexistent thread -> 404
        assert (
            await client.patch(f"/api/ai/threads/{tid}", json={"title": "Hijack"}, headers=u2)
        ).status_code == 404
        assert (
            await client.patch(f"/api/ai/threads/{tid}", json={"title": "Cross"}, headers=t2_u1)
        ).status_code == 404
        assert (
            await client.patch("/api/ai/threads/missing-id", json={"title": "Nope"}, headers=u1)
        ).status_code == 404
