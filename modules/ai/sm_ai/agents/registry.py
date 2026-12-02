"""App-scoped agent registry — stored on ``app.state``, never a process global."""

from __future__ import annotations

from typing import Any

from simple_module_core.access.permissions import grants

from sm_ai.agents.types import AgentDefinition, AiRequestContext

_STATE_ATTR = "sm_ai_agent_registry"


def is_agent_permitted(definition: AgentDefinition[Any], context: AiRequestContext) -> bool:
    """Return True when ``context`` satisfies the agent's permission and role gates.

    ``required_permissions`` uses AND semantics (all required permissions must be
    present). ``required_roles`` uses OR semantics when non-empty (at least one
    matching role must be present).
    """
    if definition.required_permissions and not all(
        grants(context.permissions, perm) for perm in definition.required_permissions
    ):
        return False
    return not (
        definition.required_roles
        and not any(role in context.roles for role in definition.required_roles)
    )


class AgentRegistry:
    """In-memory registry of named ``AgentDefinition`` objects bound to one app."""

    def __init__(self) -> None:
        self._agents: dict[str, AgentDefinition[Any]] = {}

    def register(self, definition: AgentDefinition[Any], *, overwrite: bool = False) -> None:
        agent_id = definition.id.strip()
        if not agent_id:
            raise ValueError("AgentDefinition.id must be a non-empty string.")
        if agent_id in self._agents and not overwrite:
            raise ValueError(f"Agent {agent_id!r} is already registered.")
        self._agents[agent_id] = definition

    def get(self, agent_id: str) -> AgentDefinition[Any] | None:
        return self._agents.get(agent_id)

    def all(self) -> list[AgentDefinition[Any]]:
        return list(self._agents.values())

    def list_permitted(self, context: AiRequestContext) -> list[AgentDefinition[Any]]:
        return [defn for defn in self._agents.values() if is_agent_permitted(defn, context)]


def get_registry(app: Any) -> AgentRegistry:
    """Return the app-scoped ``AgentRegistry``, creating it on ``app.state`` if absent."""
    sm_ai_services = getattr(app.state, "sm_ai", None)
    if sm_ai_services is not None and hasattr(sm_ai_services, "agent_registry"):
        existing = sm_ai_services.agent_registry
        if isinstance(existing, AgentRegistry):
            return existing
    registry = getattr(app.state, _STATE_ATTR, None)
    if not isinstance(registry, AgentRegistry):
        registry = AgentRegistry()
        setattr(app.state, _STATE_ATTR, registry)
    return registry


def register_agent(
    app: Any, definition: AgentDefinition[Any], *, overwrite: bool = False
) -> None:
    """Register an ``AgentDefinition`` on ``app.state``."""
    get_registry(app).register(definition, overwrite=overwrite)


def get_agent(app: Any, agent_id: str) -> AgentDefinition[Any] | None:
    """Look up a registered agent on ``app.state`` by ID."""
    return get_registry(app).get(agent_id)


def list_permitted_agents(app: Any, context: AiRequestContext) -> list[AgentDefinition[Any]]:
    """Return all agents registered on ``app.state`` that ``context`` may invoke."""
    return get_registry(app).list_permitted(context)
