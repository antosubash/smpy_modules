"""App-scoped GeoWiki campaign store and synthetic Sentinel-2 patch generator.

Models a realistic land-cover verification workflow:
    ``open`` -> ``submitted`` (labeler) -> ``accepted`` | ``to_fix`` (reviewer)
"""

from __future__ import annotations

import copy
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import FastAPI

from geowiki_demo import constants

ParcelStatus = Literal["open", "submitted", "accepted", "to_fix"]
VALID_TRANSITIONS: dict[ParcelStatus, frozenset[ParcelStatus]] = {
    "open": frozenset({"submitted"}),
    "to_fix": frozenset({"submitted"}),
    "submitted": frozenset({"accepted", "to_fix"}),
    "accepted": frozenset(),
}

CAMPAIGNS: dict[str, dict[str, Any]] = {
    constants.DEFAULT_CAMPAIGN_ID: {
        "id": constants.DEFAULT_CAMPAIGN_ID,
        "title": "EvoTrain Austria 2026 — Lower Austria Field Validation",
        "region": "Lower Austria (48.07°N, 16.36°E)",
        "classes": ["arable_cropland", "broadleaf_forest", "vineyard", "grassland", "urban"],
    }
}


@dataclass
class Parcel:
    id: str
    campaign_id: str
    name: str
    region: str
    lat: float
    lon: float
    area_ha: float
    land_cover: str
    status: ParcelStatus = "open"
    polygon: list[list[float]] = field(default_factory=list)
    proposed_polygon: list[list[float]] | None = None
    notes: str = ""
    reviewer_notes: str = ""
    ndvi_mean: float = 0.62
    swatch_rgb: tuple[int, int, int] = (74, 148, 86)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "campaign_id": self.campaign_id,
            "name": self.name,
            "region": self.region,
            "lat": self.lat,
            "lon": self.lon,
            "area_ha": self.area_ha,
            "land_cover": self.land_cover,
            "status": self.status,
            "polygon": copy.deepcopy(self.polygon),
            "proposed_polygon": copy.deepcopy(self.proposed_polygon),
            "notes": self.notes,
            "reviewer_notes": self.reviewer_notes,
            "ndvi_mean": self.ndvi_mean,
            "patch_ref": f"parcel:{self.id}/sentinel2",
        }


def _seed_parcels() -> dict[str, Parcel]:
    cid = constants.DEFAULT_CAMPAIGN_ID
    return {
        "P-42": Parcel(
            id="P-42",
            campaign_id=cid,
            name="Laxenburg North Strip",
            region="Mödling District",
            lat=48.0674,
            lon=16.3571,
            area_ha=4.8,
            land_cover="arable_cropland",
            status="open",
            polygon=[[18, 22], [44, 20], [46, 44], [20, 46]],
            notes="Uniform winter wheat signature in May Sentinel-2 composite.",
            ndvi_mean=0.71,
            swatch_rgb=(98, 158, 72),
        ),
        "P-43": Parcel(
            id="P-43",
            campaign_id=cid,
            name="Gumpoldskirchen Slope",
            region="Thermenregion",
            lat=48.0442,
            lon=16.2788,
            area_ha=2.3,
            land_cover="vineyard",
            status="open",
            polygon=[[56, 18], [84, 24], [80, 46], [54, 42]],
            notes="Terraced east-facing rows with bright bare-soil inter-rows.",
            ndvi_mean=0.49,
            swatch_rgb=(132, 148, 84),
        ),
        "P-44": Parcel(
            id="P-44",
            campaign_id=cid,
            name="Wienerwald Edge Plot",
            region="Baden District",
            lat=48.0121,
            lon=16.1912,
            area_ha=6.5,
            land_cover="broadleaf_forest",
            status="submitted",
            polygon=[[26, 58], [62, 56], [66, 82], [28, 84]],
            notes="Dense closed canopy beech/oak stand bordering meadow.",
            ndvi_mean=0.84,
            swatch_rgb=(42, 108, 62),
        ),
    }


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)


def render_sentinel2_png(parcel: Parcel, size: int = 32) -> bytes:
    """Build a valid tiny RGB PNG representing the parcel's Sentinel-2 patch."""
    r0, g0, b0 = parcel.swatch_rgb
    rows: list[bytes] = []
    for y in range(size):
        row = bytearray([0])  # filter type 0 (None)
        for x in range(size):
            # Subtle field-row texture + parcel boundary highlight
            border = x in (0, size - 1) or y in (0, size - 1)
            stripe = 14 if ((x + y) % 6 < 2) else -8
            if border:
                row.extend((245, 224, 92))
            else:
                row.extend(
                    (
                        max(0, min(255, r0 + stripe)),
                        max(0, min(255, g0 + stripe)),
                        max(0, min(255, b0 + stripe)),
                    )
                )
        rows.append(bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack("!IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, level=6))
        + _png_chunk(b"IEND", b"")
    )


class GeoWikiStore:
    """In-memory app-scoped store for the GeoWiki Demo workflow."""

    def __init__(self) -> None:
        self._parcels: dict[str, Parcel] = _seed_parcels()

    def reset(self) -> list[dict[str, Any]]:
        self._parcels = _seed_parcels()
        return self.list_parcels()

    def list_parcels(self, campaign_id: str | None = None) -> list[dict[str, Any]]:
        items = self._parcels.values()
        if campaign_id is not None:
            items = [p for p in items if p.campaign_id == campaign_id]
        return [p.to_dict() for p in items]

    def get(self, parcel_id: str) -> Parcel | None:
        return self._parcels.get(parcel_id)

    def propose_delineation(self, parcel_id: str, polygon: list[list[float]]) -> Parcel:
        parcel = self._require(parcel_id)
        parcel.proposed_polygon = polygon
        return parcel

    def submit_annotation(
        self, parcel_id: str, *, land_cover: str, notes: str = ""
    ) -> Parcel:
        parcel = self._require(parcel_id)
        self._transition(parcel, "submitted")
        parcel.land_cover = land_cover
        if notes:
            parcel.notes = notes
        if parcel.proposed_polygon:
            parcel.polygon = copy.deepcopy(parcel.proposed_polygon)
            parcel.proposed_polygon = None
        return parcel

    def accept_annotation(self, parcel_id: str, *, reviewer_notes: str = "") -> Parcel:
        parcel = self._require(parcel_id)
        self._transition(parcel, "accepted")
        if reviewer_notes:
            parcel.reviewer_notes = reviewer_notes
        return parcel

    def reject_annotation(self, parcel_id: str, *, reviewer_notes: str) -> Parcel:
        parcel = self._require(parcel_id)
        self._transition(parcel, "to_fix")
        parcel.reviewer_notes = reviewer_notes
        return parcel

    def _require(self, parcel_id: str) -> Parcel:
        parcel = self._parcels.get(parcel_id)
        if parcel is None:
            raise KeyError(f"Unknown parcel {parcel_id!r}")
        return parcel

    @staticmethod
    def _transition(parcel: Parcel, target: ParcelStatus) -> None:
        if target not in VALID_TRANSITIONS[parcel.status]:
            raise ValueError(
                f"Cannot transition parcel {parcel.id} from {parcel.status!r} to {target!r}"
            )
        parcel.status = target


def get_store(app: FastAPI) -> GeoWikiStore:
    """Return the app-scoped ``GeoWikiStore``, creating it on first access."""
    store: GeoWikiStore | None = getattr(app.state, "geowiki_demo_store", None)
    if store is None:
        store = GeoWikiStore()
        app.state.geowiki_demo_store = store
    return store
