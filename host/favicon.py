"""Serve ``/favicon.ico`` on the demo host so browsers stop logging 404s (#474).

When branding resolves a custom favicon for the request (system or active
tenant), ``GET`` redirects to ``/api/branding/favicon?v=<id>`` and ``HEAD``
answers directly from the resolved branding asset (since ``/api/branding/favicon``
is GET-only). Otherwise a minimal built-in 16x16 ICO is served with
``Cache-Control: no-cache`` + ``ETag`` so configuring branding later takes
effect immediately. Registered as an unthrottled exact public route (``GET``
and ``HEAD``) so anonymous pages do not redirect to sign-in or spend
``rate_limit_public``.
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from typing import Any

from branding.core.tenant_branding import resolve as resolve_branding
from branding.web.endpoints import assets as branding_assets
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from file_storage.web.deps import get_file_storage_service
from simple_module_core.app_state import get_public_routes

FAVICON_PATH = "/favicon.ico"
_BRANDING_FAVICON_URL = "/api/branding/favicon"
_ICO_MEDIA_TYPE = "image/x-icon"


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _build_default_ico() -> bytes:
    """Build a valid 16x16 RGBA PNG wrapped in a single-entry ICO container."""
    width = height = 16
    # Slate-blue rounded square (rgba: #2563eb) on a transparent background.
    fill = bytes((0x25, 0x63, 0xEB, 0xFF))
    clear = bytes((0x00, 0x00, 0x00, 0x00))
    rows: list[bytes] = []
    for y in range(height):
        row = bytearray(b"\x00")  # filter type 0 (None)
        for x in range(width):
            corner = (x in (0, 15) and y in (0, 15)) or (
                (x in (0, 15) and y in (1, 14)) or (y in (0, 15) and x in (1, 14))
            )
            row.extend(clear if corner else fill)
        rows.append(bytes(row))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(b"".join(rows), level=9))
        + _png_chunk(b"IEND", b"")
    )
    # ICONDIR (6 bytes) + ICONDIRENTRY (16 bytes) + embedded PNG bytes.
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", width, height, 0, 0, 1, 32, len(png), 22)
    return header + entry + png


DEFAULT_ICO: bytes = _build_default_ico()
_DEFAULT_ETAG: str = f'"{hashlib.sha256(DEFAULT_ICO).hexdigest()[:16]}"'


async def _resolved_favicon_id(request: Request) -> tuple[str, str | None]:
    """Return ``(favicon_file_id, tenant_id)`` for the request's effective branding."""
    if getattr(request.app.state, "branding", None) is None:
        return "", None
    resolved = await resolve_branding(request)
    raw = getattr(resolved.settings, "favicon_file_id", "") or ""
    return raw.strip(), resolved.tenant_id


def _if_none_match_hit(request: Request, etag: str) -> bool:
    header = request.headers.get("if-none-match", "")
    if not header:
        return False
    tokens = [part.strip() for part in header.split(",")]
    return "*" in tokens or etag in tokens or f"W/{etag}" in tokens


def _default_response(request: Request) -> Response:
    headers = {
        "Cache-Control": "no-cache",
        "ETag": _DEFAULT_ETAG,
        "X-Content-Type-Options": "nosniff",
    }
    if _if_none_match_hit(request, _DEFAULT_ETAG):
        return Response(status_code=304, headers=headers)
    headers["Content-Length"] = str(len(DEFAULT_ICO))
    body = b"" if request.method == "HEAD" else DEFAULT_ICO
    return Response(content=body, media_type=_ICO_MEDIA_TYPE, headers=headers)


async def _head_custom_favicon(request: Request, storage: Any) -> Response | None:
    """Serve ``HEAD /favicon.ico`` directly when custom branding is configured.

    ``/api/branding/favicon`` only accepts ``GET``, so redirecting a ``HEAD``
    request there would answer 405 when the client follows the redirect.
    """
    try:
        asset_resp = await branding_assets._serve(request, storage, "favicon_file_id")
    except HTTPException:
        return None
    if isinstance(asset_resp, StreamingResponse):
        aclose = getattr(asset_resp.body_iterator, "aclose", None)
        if callable(aclose):
            await aclose()
        headers = dict(asset_resp.headers)
        headers["Cache-Control"] = "no-cache"
        return Response(content=b"", status_code=200, headers=headers)
    return asset_resp


def register(app: FastAPI) -> None:
    """Mount ``GET``/``HEAD /favicon.ico`` and exempt it from auth and rate limits."""
    registry = get_public_routes(app)
    if registry is not None:
        registry.add_exact(FAVICON_PATH, methods={"GET", "HEAD"}, rate="off")

    @app.api_route(FAVICON_PATH, methods=["GET", "HEAD"], include_in_schema=False)
    async def favicon(
        request: Request,
        storage: Any = Depends(get_file_storage_service),
    ) -> Response:
        favicon_id, tenant_id = await _resolved_favicon_id(request)
        if favicon_id:
            if request.method == "HEAD":
                head_resp = await _head_custom_favicon(request, storage)
                if head_resp is not None:
                    return head_resp
                return _default_response(request)
            cache = "private, no-cache" if tenant_id is not None else "no-cache"
            return RedirectResponse(
                url=f"{_BRANDING_FAVICON_URL}?v={favicon_id}",
                status_code=302,
                headers={"Cache-Control": cache},
            )
        return _default_response(request)
