"""Single-call (fast / vision tiers) and embeddings helpers for GeoWiki Demo.

Demonstrates:
- ``sm_ai.contracts.call(instruction, output_type, tier="fast", request_charge=...)``
- ``sm_ai.contracts.call(instruction, output_type, images=[BinaryContent(...)], tier="vision")``
- ``sm_ai.contracts.resolve_embedder()`` + ``embedding_dim()``
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import BinaryContent
from sm_ai.contracts import AiCallResult, call, embedding_dim, resolve_embedder

from geowiki_demo.domain.store import Parcel, render_sentinel2_png


class QuickClassification(BaseModel):
    """Structured output returned by the fast-tier single-call classifier."""

    land_cover: str = Field(description="Predicted land-cover class slug.")
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence score in [0, 1].")
    rationale: str = Field(description="One-sentence agronomic/GIS explanation.")


class PatchInspection(BaseModel):
    """Structured output returned by the vision-tier Sentinel-2 patch inspector."""

    dominant_color: str = Field(description="Dominant visual tone observed in the patch.")
    homogeneity: str = Field(description="Brief note on parcel homogeneity or striping.")
    recommended_class: str = Field(description="Suggested land-cover class.")


async def quick_classify_parcel(
    parcel: Parcel,
    *,
    request_charge: Any = None,
) -> AiCallResult[QuickClassification]:
    """Run a single metered structured call on the ``fast`` tier (falls back to ``chat``)."""
    instruction = (
        f"Classify Austrian parcel {parcel.id} ({parcel.name}, {parcel.region}). "
        f"Area: {parcel.area_ha} ha, mean NDVI: {parcel.ndvi_mean}, "
        f"current label: {parcel.land_cover}, field notes: {parcel.notes!r}. "
        "Choose land_cover from: arable_cropland, broadleaf_forest, vineyard, grassland, urban. "
        "Return a concise structured classification."
    )
    return await call(
        instruction,
        QuickClassification,
        tier="fast",
        request_charge=request_charge,
    )


async def inspect_parcel_patch(
    parcel: Parcel,
    *,
    request_charge: Any = None,
) -> AiCallResult[PatchInspection]:
    """Run a single metered multimodal call on the ``vision`` tier (falls back to ``chat``)."""
    patch = BinaryContent(data=render_sentinel2_png(parcel), media_type="image/png")
    instruction = (
        f"Inspect this Sentinel-2 RGB patch for parcel {parcel.id} ({parcel.name}). "
        f"Current label: {parcel.land_cover}; mean NDVI: {parcel.ndvi_mean}. "
        "Describe dominant_color, homogeneity, and recommended_class."
    )
    return await call(
        instruction,
        PatchInspection,
        images=[patch],
        tier="vision",
        request_charge=request_charge,
    )


async def embed_parcel_notes(parcel: Parcel) -> dict[str, Any]:
    """Embed a parcel's summary text via ``resolve_embedder()`` and ``embedding_dim()``."""
    embedder = resolve_embedder()
    text = f"{parcel.id} {parcel.name} ({parcel.land_cover}): {parcel.notes}"
    result = await embedder.embed_documents([text])
    vector = list(result.embeddings[0])
    return {
        "parcel_id": parcel.id,
        "configured_dim": embedding_dim(),
        "actual_dim": len(vector),
    }
