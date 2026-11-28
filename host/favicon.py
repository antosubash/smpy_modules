"""Serve ``/favicon.ico`` on the demo host so browsers stop logging 404s (#474).

When the branding module has a custom favicon configured, redirect to its
anonymous ``/api/branding/favicon`` route; otherwise serve a minimal built-in
16x16 ICO icon. Registered as an unthrottled exact public route (``GET`` and
``HEAD``) so anonymous pages do not redirect to sign-in or spend
``rate_limit_public``.
"""

from __future__ import annotations

import struct
import zlib

from fastapi import FastAPI, Request, Response
from fastapi.responses import RedirectResponse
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


def _branding_favicon_id(app: FastAPI) -> str:
    branding = getattr(app.state, "branding", None)
    settings = getattr(branding, "settings", None)
    raw = getattr(settings, "favicon_file_id", "") or ""
    return raw.strip()


def register(app: FastAPI) -> None:
    """Mount ``GET``/``HEAD /favicon.ico`` and exempt it from auth and rate limits."""
    registry = get_public_routes(app)
    if registry is not None:
        registry.add_exact(FAVICON_PATH, methods={"GET", "HEAD"}, rate="off")

    @app.api_route(FAVICON_PATH, methods=["GET", "HEAD"], include_in_schema=False)
    async def favicon(request: Request) -> Response:
        favicon_id = _branding_favicon_id(request.app)
        if favicon_id:
            return RedirectResponse(
                url=f"{_BRANDING_FAVICON_URL}?v={favicon_id}",
                status_code=302,
                headers={"Cache-Control": "no-cache"},
            )
        headers = {
            "Cache-Control": "public, max-age=86400",
            "Content-Length": str(len(DEFAULT_ICO)),
            "X-Content-Type-Options": "nosniff",
        }
        body = b"" if request.method == "HEAD" else DEFAULT_ICO
        return Response(content=body, media_type=_ICO_MEDIA_TYPE, headers=headers)
