"""Integration tests for ``GET /api/ai/agents``."""

from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel
from sm_ai.contracts import AgentDefinition, register_agent

from tests.support.agent_api_app import agent_api_app, user_headers


async def test_agents_requires_authentication():
    async with agent_api_app() as (_app, client):
        res = await client.get("/api/ai/agents")
        assert res.status_code == 401


async def test_agents_requires_tenant_in_multi_tenant_mode():
    async with agent_api_app(multi_tenant=True) as (_app, client):
        res = await client.get("/api/ai/agents", headers={"X-Test-User": "u1"})
        assert res.status_code == 403


async def test_agents_filters_by_roles_and_permissions():
    async with agent_api_app() as (app, client):
        register_agent(
            app,
            AgentDefinition(
                id="public.helper",
                title="Public Helper",
                agent=Agent(model=TestModel(custom_output_text="ok")),
                deps_factory=lambda _ctx: None,
                tier="fast",
            ),
        )
        register_agent(
            app,
            AgentDefinition(
                id="reviewer.only",
                title="Reviewer Agent",
                agent=Agent(model=TestModel(custom_output_text="ok")),
                deps_factory=lambda _ctx: None,
                tier="chat",
                required_roles=("reviewer", "admin"),
            ),
        )
        register_agent(
            app,
            AgentDefinition(
                id="perm.gated",
                title="Permission Agent",
                agent=Agent(model=TestModel(custom_output_text="ok")),
                deps_factory=lambda _ctx: None,
                tier="vision",
                required_permissions=("geo.edit", "geo.ai"),
            ),
        )

        # Labeler sees only public.helper
        res = await client.get(
            "/api/ai/agents", headers=user_headers("u1", roles="labeler", perms="geo.edit")
        )
        assert res.status_code == 200
        assert [a["id"] for a in res.json()["agents"]] == ["public.helper"]
        assert res.json()["agents"][0] == {
            "id": "public.helper",
            "title": "Public Helper",
            "tier": "fast",
            "available": True,
        }

        # Reviewer with both permissions sees all three
        res = await client.get(
            "/api/ai/agents",
            headers=user_headers("u2", roles="reviewer", perms="geo.edit,geo.ai"),
        )
        assert res.status_code == 200
        ids = {a["id"] for a in res.json()["agents"]}
        assert ids == {"public.helper", "reviewer.only", "perm.gated"}
