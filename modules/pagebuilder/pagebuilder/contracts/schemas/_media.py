"""Media assets, their metadata, and where they are used."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PuckData = dict[str, Any]


class MediaAssetVariant(BaseModel):
    """One server-generated derivative of an uploaded image.

    Width is the canonical key for ``srcset`` so it's required; height is
    optional because some derivatives (e.g. a same-size webp transcode of
    a non-decodable input) may not carry it back.
    """

    filename: str
    url: str
    content_type: str
    width: int
    height: int | None = None
    size_bytes: int


class MediaAssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    original_filename: str
    content_type: str
    size_bytes: int
    url: str
    width: int | None = None
    height: int | None = None
    folder: str | None = None
    alt_text: str = ""
    caption: str = ""
    credit: str = ""
    variants: dict[str, MediaAssetVariant] = Field(default_factory=dict)
    created_at: datetime


class MediaAssetListResponse(BaseModel):
    """Cursor-paginated page of media assets.

    ``next_cursor`` is the ``id`` to pass back as the ``cursor`` query
    param to fetch the next page (assets are returned newest-first, so
    the cursor advances toward smaller ids). ``None`` when there are no
    more rows. ``folders`` is the full set of distinct folder names in
    the library — independent of the current filter so the sidebar
    doesn't disappear when the user drills in.
    """

    items: list[MediaAssetRead]
    next_cursor: int | None = None
    folders: list[str] = Field(default_factory=list)
    total: int | None = None
    """Row count matching the filters. Only set for offset paging — cursor
    paging deliberately avoids the extra COUNT query."""


class MediaAssetUpdate(BaseModel):
    """The describable fields. The bytes are replaced through upload, not here."""

    alt_text: str | None = Field(default=None, max_length=500)
    caption: str | None = Field(default=None, max_length=500)
    credit: str | None = Field(default=None, max_length=200)


class MediaUsage(BaseModel):
    """One page referencing the asset."""

    page_id: int
    title: str
    slug: str
    status: str
    draft_only: bool


class ExternalMediaUsage(BaseModel):
    """One reference to the asset from another mounted module (e.g. News)."""

    kind: str
    id: str | int
    title: str
    url: str
    draft_only: bool = False


class MediaAssetDetail(BaseModel):
    """An asset plus where it is used.

    The usage list travels with the asset because every question worth asking on
    the detail screen — can I delete this, will editing the alt text change
    anything, who depends on it — is a question about that list.
    """

    asset: MediaAssetRead
    used_in: list[MediaUsage] = Field(default_factory=list)
    used_in_total: int = 0
    external_usages: list[ExternalMediaUsage] = Field(default_factory=list)
    external_usages_total: int = 0


class SuggestAltTextRequest(BaseModel):
    """Request body for AI alt-text suggestion on one media asset."""

    locale: str | None = Field(default=None, max_length=12)


class SuggestAltTextResponse(BaseModel):
    """AI-suggested alt text; returned for editor review without mutating the asset."""

    alt_text: str
    locale: str
    model_name: str


class BulkSuggestAltTextRequest(BaseModel):
    """Request body for bulk AI alt-text suggestion over assets with empty alt text."""

    locale: str | None = Field(default=None, max_length=12)
    folder: str | None = Field(default=None, max_length=300)
    limit: int = Field(default=50, ge=1, le=100)


class BulkAltTextItem(BaseModel):
    """One asset's suggested alt text (or error) from a bulk suggestion job."""

    asset_id: int
    original_filename: str
    url: str
    suggested_alt_text: str | None = None
    model_name: str | None = None
    error: str | None = None


class BulkAltTextJobRead(BaseModel):
    """Status and reviewable suggestions for a bulk alt-text background job."""

    job_id: str
    status: Literal["queued", "running", "succeeded", "failed"]
    locale: str
    total: int = 0
    processed: int = 0
    suggestions: list[BulkAltTextItem] = Field(default_factory=list)
    error: str | None = None
