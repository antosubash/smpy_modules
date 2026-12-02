"""GeoWiki Field Assistant agent definition and app-startup registration."""

from __future__ import annotations

from fastapi import FastAPI
from pydantic_ai import Agent, RunContext
from sm_ai.contracts import AgentDefinition, register_agent

from geowiki_demo import constants
from geowiki_demo.agents.deps import (
    GeoWikiDeps,
    authorize_campaign_scope,
    make_attachment_resolver,
    make_deps_factory,
)
from geowiki_demo.agents.tools import build_geowiki_toolset

_SYSTEM_INSTRUCTIONS = (
    "You are the GeoWiki Field Assistant for land-cover verification campaigns. "
    "Be concise, factual, and always call tools to inspect parcels rather than guessing. "
    "Workflow: open -> submitted (via submit_annotation) -> accepted or to_fix "
    "(via accept_annotation / reject_annotation). "
    "When asked to inspect a parcel, call get_parcel_info so the map highlights it. "
    "When asked to refine or propose a boundary, call propose_delineation. "
    "When asked to submit, accept, or reject a parcel, call the matching tool directly "
    "(the platform handles human-in-the-loop approval automatically)."
)


def build_geowiki_agent() -> Agent[GeoWikiDeps, str]:
    """Create the Pydantic AI Agent wired with dynamic instructions and PermissionedToolset."""
    agent: Agent[GeoWikiDeps, str] = Agent(
        deps_type=GeoWikiDeps,
        toolsets=[build_geowiki_toolset()],
    )

    @agent.instructions
    def active_parcel_context(ctx: RunContext[GeoWikiDeps]) -> str:
        """Single combined system prompt (vLLM/Qwen templates require one leading system msg)."""
        parts = [_SYSTEM_INSTRUCTIONS, f"Active campaign: {ctx.deps.campaign_id}."]
        if ctx.deps.active_parcel_id:
            parts.append(f"The user currently has parcel {ctx.deps.active_parcel_id} selected.")
        return "\n\n".join(parts)

    return agent


def build_agent_definition(app: FastAPI) -> AgentDefinition[GeoWikiDeps]:
    """Construct the ``AgentDefinition`` registering every ``simple_module_ai`` hook."""
    return AgentDefinition(
        id=constants.AGENT_ASSISTANT_ID,
        title=constants.AGENT_ASSISTANT_TITLE,
        agent=build_geowiki_agent(),
        deps_factory=make_deps_factory(app),
        tier="chat",
        required_permissions=(constants.PERM_LABEL,),
        authorize_scope=authorize_campaign_scope,
        attachment_resolver=make_attachment_resolver(app),
        max_requests=10,
        max_tokens=16_000,
    )


def register_geowiki_agents(app: FastAPI) -> AgentDefinition[GeoWikiDeps]:
    """Register the GeoWiki Field Assistant on ``app.state.sm_ai``."""
    definition = build_agent_definition(app)
    register_agent(app, definition)
    return definition
