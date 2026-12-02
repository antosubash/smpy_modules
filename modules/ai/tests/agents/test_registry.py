"""Tests for app-scoped AgentRegistry and permission/role filtering."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel
from sm_ai.agents.registry import (
    AgentRegistry,
    get_agent,
    list_permitted_agents,
    register_agent,
)
from sm_ai.agents.types import AgentDefinition, AiRequestContext


def _defn(
    agent_id: str,
    *,
    permissions: tuple[str, ...] = (),
    roles: tuple[str, ...] = (),
) -> AgentDefinition[None]:
    return AgentDefinition(
        id=agent_id,
        title=f"Agent {agent_id}",
        agent=Agent(TestModel()),
        deps_factory=lambda _ctx: None,
        required_permissions=permissions,
        required_roles=roles,
    )


def test_registry_is_app_scoped_not_process_global() -> None:
    app_a = FastAPI()
    app_b = FastAPI()
    register_agent(app_a, _defn("geowiki.assistant"))

    assert get_agent(app_a, "geowiki.assistant") is not None
    assert get_agent(app_b, "geowiki.assistant") is None


def test_registry_rejects_duplicate_and_empty_ids() -> None:
    reg = AgentRegistry()
    with pytest.raises(ValueError, match="non-empty"):
        reg.register(_defn("   "))

    reg.register(_defn("a.one"))
    with pytest.raises(ValueError, match="already registered"):
        reg.register(_defn("a.one"))

    updated = _defn("a.one", roles=("reviewer",))
    reg.register(updated, overwrite=True)
    assert reg.get("a.one") == updated


def test_list_permitted_agents_enforces_permissions_and_roles() -> None:
    app = FastAPI()
    register_agent(app, _defn("public"))
    register_agent(app, _defn("labeler_only", roles=("labeler", "reviewer")))
    register_agent(app, _defn("reviewer_only", roles=("reviewer",)))
    register_agent(app, _defn("needs_two_perms", permissions=("ai.use", "geo.write")))
    register_agent(
        app,
        _defn("strict", permissions=("geo.review",), roles=("reviewer", "admin")),
    )

    labeler_ctx = AiRequestContext(
        tenant_id="t1",
        user_id="u1",
        roles=frozenset({"labeler"}),
        permissions=frozenset({"ai.use"}),
    )
    assert [a.id for a in list_permitted_agents(app, labeler_ctx)] == [
        "public",
        "labeler_only",
    ]

    reviewer_ctx = AiRequestContext(
        tenant_id="t1",
        user_id="u2",
        roles=frozenset({"reviewer"}),
        permissions=frozenset({"ai.use", "geo.write", "geo.review"}),
    )
    assert [a.id for a in list_permitted_agents(app, reviewer_ctx)] == [
        "public",
        "labeler_only",
        "reviewer_only",
        "needs_two_perms",
        "strict",
    ]


def test_wildcard_permission_grant_and_independent_roles() -> None:
    app = FastAPI()
    register_agent(app, _defn("perm_only", permissions=("geo.write", "geo.review")))
    register_agent(
        app, _defn("perm_and_role", permissions=("geo.write",), roles=("reviewer",))
    )

    # Framework admin holding "*" satisfies required_permissions, not required_roles.
    wildcard_no_role = AiRequestContext(
        tenant_id="t1", user_id="admin1", roles=frozenset({"admin"}), permissions=frozenset({"*"})
    )
    assert [a.id for a in list_permitted_agents(app, wildcard_no_role)] == ["perm_only"]

    # Holding "*" AND the required role satisfies both.
    wildcard_with_role = AiRequestContext(
        tenant_id="t1",
        user_id="admin2",
        roles=frozenset({"reviewer"}),
        permissions=frozenset({"*"}),
    )
    assert [a.id for a in list_permitted_agents(app, wildcard_with_role)] == [
        "perm_only",
        "perm_and_role",
    ]
