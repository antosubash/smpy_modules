"""Permission- and HITL-approval-gated GeoWiki agent toolset.

Demonstrates:
- ``FunctionToolset[GeoWikiDeps]`` wrapped in ``PermissionedToolset``
- Dynamic per-request ``AiRequestContext`` lookup (``context=lambda ctx: ctx.deps.ai_context``)
- Distinct labeler (``geowiki_demo.label``) vs reviewer (``geowiki_demo.review``) policies
- Human-in-the-loop (HITL) approval via ``ToolPolicy(requires_approval=True)``
- Real-time AG-UI ``CUSTOM`` SSE events via ``ctx.deps.emit(...)``
"""

from __future__ import annotations

from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import PermissionedToolset, ToolPolicy

from geowiki_demo import constants
from geowiki_demo.agents.deps import GeoWikiDeps


def build_geowiki_toolset() -> PermissionedToolset[GeoWikiDeps]:
    """Build the permissioned toolset for the GeoWiki Field Assistant."""
    tools: FunctionToolset[GeoWikiDeps] = FunctionToolset()

    @tools.tool
    async def list_campaign_parcels(ctx: RunContext[GeoWikiDeps]) -> dict[str, Any]:
        """List all parcels in the current GeoWiki campaign with their status and land cover."""
        parcels = ctx.deps.store.list_parcels(ctx.deps.campaign_id)
        return {
            "campaign_id": ctx.deps.campaign_id,
            "active_parcel_id": ctx.deps.active_parcel_id,
            "parcels": [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "land_cover": p["land_cover"],
                    "status": p["status"],
                    "area_ha": p["area_ha"],
                    "ndvi_mean": p["ndvi_mean"],
                }
                for p in parcels
            ],
        }

    @tools.tool
    async def get_parcel_info(ctx: RunContext[GeoWikiDeps], parcel_id: str) -> dict[str, Any]:
        """Inspect a parcel's details, NDVI, coordinates, and highlight it on the map."""
        parcel = ctx.deps.store.get(parcel_id)
        if parcel is None:
            return {"error": f"Parcel {parcel_id!r} was not found."}
        await ctx.deps.emit(
            constants.EVENT_MAP_HIGHLIGHT,
            {
                "parcelId": parcel.id,
                "name": parcel.name,
                "lat": parcel.lat,
                "lon": parcel.lon,
                "status": parcel.status,
            },
        )
        return parcel.to_dict()

    @tools.tool
    async def propose_delineation(
        ctx: RunContext[GeoWikiDeps],
        parcel_id: str,
        rationale: str,
    ) -> dict[str, Any]:
        """Propose a refined boundary polygon for a parcel and preview it on the map."""
        parcel = ctx.deps.store.get(parcel_id)
        if parcel is None:
            return {"error": f"Parcel {parcel_id!r} was not found."}
        # Slight inward/refined geometry offset around the parcel's existing polygon.
        refined = [[round(x + 2.0, 1), round(y - 1.5, 1)] for x, y in parcel.polygon]
        ctx.deps.store.propose_delineation(parcel_id, refined)
        await ctx.deps.emit(
            constants.EVENT_MAP_PROPOSAL,
            {
                "parcelId": parcel.id,
                "polygon": refined,
                "rationale": rationale,
            },
        )
        return {
            "parcel_id": parcel.id,
            "proposed_polygon": refined,
            "rationale": rationale,
            "next_step": (
                "Call submit_annotation if the user wants to submit this parcel for review."
            ),
        }

    @tools.tool
    async def submit_annotation(
        ctx: RunContext[GeoWikiDeps],
        parcel_id: str,
        land_cover: str,
        notes: str = "",
    ) -> dict[str, Any]:
        """Submit a parcel's land-cover label and geometry for reviewer verification (HITL)."""
        try:
            parcel = ctx.deps.store.submit_annotation(parcel_id, land_cover=land_cover, notes=notes)
        except (KeyError, ValueError) as exc:
            return {"error": str(exc)}
        payload = parcel.to_dict()
        await ctx.deps.emit(constants.EVENT_PARCEL_UPDATED, {"parcel": payload})
        return {"submitted": True, "parcel": payload}

    @tools.tool
    async def accept_annotation(
        ctx: RunContext[GeoWikiDeps],
        parcel_id: str,
        reviewer_notes: str = "Verified against Sentinel-2 composite.",
    ) -> dict[str, Any]:
        """Accept a submitted parcel annotation (reviewer-only, requires HITL approval)."""
        try:
            parcel = ctx.deps.store.accept_annotation(parcel_id, reviewer_notes=reviewer_notes)
        except (KeyError, ValueError) as exc:
            return {"error": str(exc)}
        payload = parcel.to_dict()
        await ctx.deps.emit(constants.EVENT_PARCEL_UPDATED, {"parcel": payload})
        return {"accepted": True, "parcel": payload}

    @tools.tool
    async def reject_annotation(
        ctx: RunContext[GeoWikiDeps],
        parcel_id: str,
        reviewer_notes: str,
    ) -> dict[str, Any]:
        """Send a submitted parcel back to 'to_fix' with reviewer feedback (reviewer-only, HITL)."""
        try:
            parcel = ctx.deps.store.reject_annotation(parcel_id, reviewer_notes=reviewer_notes)
        except (KeyError, ValueError) as exc:
            return {"error": str(exc)}
        payload = parcel.to_dict()
        await ctx.deps.emit(constants.EVENT_PARCEL_UPDATED, {"parcel": payload})
        return {"rejected": True, "parcel": payload}

    policies: dict[str, ToolPolicy] = {
        "list_campaign_parcels": ToolPolicy(permissions=(constants.PERM_LABEL,)),
        "get_parcel_info": ToolPolicy(permissions=(constants.PERM_LABEL,)),
        "propose_delineation": ToolPolicy(permissions=(constants.PERM_LABEL,)),
        "submit_annotation": ToolPolicy(
            permissions=(constants.PERM_LABEL,),
            requires_approval=True,
            approval_metadata={
                "action": "submit_annotation",
                "risk": "medium",
                "summary": "Submit land-cover annotation for campaign review",
            },
        ),
        "accept_annotation": ToolPolicy(
            permissions=(constants.PERM_REVIEW,),
            requires_approval=True,
            approval_metadata={
                "action": "accept_annotation",
                "risk": "high",
                "summary": "Accept and finalize submitted parcel annotation",
            },
        ),
        "reject_annotation": ToolPolicy(
            permissions=(constants.PERM_REVIEW,),
            requires_approval=True,
            approval_metadata={
                "action": "reject_annotation",
                "risk": "high",
                "summary": "Reject submitted annotation and return parcel to 'to_fix'",
            },
        ),
    }

    return PermissionedToolset(
        wrapped=tools,
        policies=policies,
        context=lambda run_ctx: run_ctx.deps.ai_context,
    )
