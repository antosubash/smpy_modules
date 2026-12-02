"""REST API endpoints for the GeoWiki Demo parcel workflow and single-call AI helpers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from simple_module_hosting.auth.permissions import RequiresPermission
from sm_ai.contracts import AiCallError, AiError, RequiresAiRequest, status

from geowiki_demo import constants
from geowiki_demo.agents.helpers import (
    embed_parcel_notes,
    inspect_parcel_patch,
    quick_classify_parcel,
)
from geowiki_demo.domain.store import CAMPAIGNS, get_store, render_sentinel2_png

router = APIRouter()


class ParcelListOut(BaseModel):
    campaign: dict[str, Any]
    parcels: list[dict[str, Any]]
    ai_slots: dict[str, bool]


@router.get(
    "/parcels",
    response_model=ParcelListOut,
    dependencies=[Depends(RequiresPermission(constants.PERM_LABEL))],
)
async def list_parcels(request: Request) -> ParcelListOut:
    """Return the active campaign, current parcels, and live AI slot availability."""
    store = get_store(request.app)
    slots = status()
    return ParcelListOut(
        campaign=CAMPAIGNS[constants.DEFAULT_CAMPAIGN_ID],
        parcels=store.list_parcels(constants.DEFAULT_CAMPAIGN_ID),
        ai_slots=dict(slots),
    )


@router.get(
    "/parcels/{parcel_id}/patch.png",
    dependencies=[Depends(RequiresPermission(constants.PERM_LABEL))],
)
async def get_parcel_patch(parcel_id: str, request: Request) -> Response:
    """Serve the parcel's synthetic Sentinel-2 RGB patch as PNG for UI thumbnails."""
    parcel = get_store(request.app).get(parcel_id)
    if parcel is None:
        raise HTTPException(status_code=404, detail=f"Parcel {parcel_id!r} not found")
    return Response(content=render_sentinel2_png(parcel, size=64), media_type="image/png")


@router.post(
    "/parcels/{parcel_id}/quick-classify",
    dependencies=[Depends(RequiresPermission(constants.PERM_LABEL))],
)
async def quick_classify(
    parcel_id: str,
    request: Request,
    charge: Any = RequiresAiRequest(),
) -> dict[str, Any]:
    """Single-call ``fast``-tier structured classification using ``sm_ai.contracts.call``."""
    parcel = get_store(request.app).get(parcel_id)
    if parcel is None:
        raise HTTPException(status_code=404, detail=f"Parcel {parcel_id!r} not found")
    try:
        result = await quick_classify_parcel(parcel, request_charge=charge)
    except AiCallError as exc:
        detail = {"code": exc.code, "message": str(exc)}
        raise HTTPException(status_code=503, detail=detail) from exc
    return {
        "parcel_id": parcel.id,
        "tier": "fast",
        "model_name": result.model_name,
        "classification": result.output.model_dump(),
    }


@router.post(
    "/parcels/{parcel_id}/inspect-patch",
    dependencies=[Depends(RequiresPermission(constants.PERM_LABEL))],
)
async def inspect_patch(
    parcel_id: str,
    request: Request,
    charge: Any = RequiresAiRequest(),
) -> dict[str, Any]:
    """Single-call ``vision``-tier patch inspection using ``sm_ai.contracts.call``."""
    parcel = get_store(request.app).get(parcel_id)
    if parcel is None:
        raise HTTPException(status_code=404, detail=f"Parcel {parcel_id!r} not found")
    try:
        result = await inspect_parcel_patch(parcel, request_charge=charge)
    except AiCallError as exc:
        detail = {"code": exc.code, "message": str(exc)}
        raise HTTPException(status_code=503, detail=detail) from exc
    return {
        "parcel_id": parcel.id,
        "tier": "vision",
        "model_name": result.model_name,
        "inspection": result.output.model_dump(),
    }


@router.post(
    "/parcels/{parcel_id}/embed",
    dependencies=[Depends(RequiresPermission(constants.PERM_LABEL))],
)
async def embed_notes(parcel_id: str, request: Request) -> dict[str, Any]:
    """Demonstrate ``resolve_embedder()`` + ``embedding_dim()`` on parcel notes."""
    parcel = get_store(request.app).get(parcel_id)
    if parcel is None:
        raise HTTPException(status_code=404, detail=f"Parcel {parcel_id!r} not found")
    try:
        return await embed_parcel_notes(parcel)
    except AiError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/reset",
    dependencies=[Depends(RequiresPermission(constants.PERM_LABEL))],
)
async def reset_demo(request: Request) -> dict[str, Any]:
    """Reset the demo parcels back to their initial campaign state."""
    parcels = get_store(request.app).reset()
    return {"parcels": parcels}
