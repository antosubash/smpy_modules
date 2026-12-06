"""Permanent compatibility redirects for the former AI view prefix."""

import re

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from sm_ai.core import constants

router = APIRouter()


@router.api_route("/{path:path}", methods=constants.LEGACY_VIEW_METHODS)
async def redirect_view(request: Request, path: str = "") -> RedirectResponse:
    # Keep escaped path segments and repeated/escaped query parameters intact.
    old_path = request.scope["raw_path"].decode("ascii")
    root_path = request.scope.get("root_path", "")
    prefix = constants.LEGACY_VIEW_PREFIX
    if root_path and request.scope["path"].startswith(root_path + "/"):
        prefix = root_path + prefix
    # Routing decodes escapes: each raw byte or %XX token is one prefix byte.
    tokens = re.findall(r"%[0-9a-fA-F]{2}|.", old_path)
    suffix = "".join(tokens[len(prefix.encode("utf-8")) :])
    target = root_path + constants.VIEW_PREFIX + suffix
    if query := request.scope["query_string"].decode("ascii"):
        target += "?" + query
    return RedirectResponse(target, status_code=308)
