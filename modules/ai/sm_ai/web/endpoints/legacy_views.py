"""Permanent compatibility redirects for the former AI view prefix."""

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from sm_ai.core import constants

router = APIRouter()


@router.api_route("/{path:path}", methods=constants.LEGACY_VIEW_METHODS)
async def redirect_view(request: Request, path: str = "") -> RedirectResponse:
    # Keep escaped path segments and repeated/escaped query parameters intact.
    old_path = request.scope["raw_path"].decode("ascii")
    target = constants.VIEW_PREFIX + old_path.removeprefix(constants.LEGACY_VIEW_PREFIX)
    if query := request.scope["query_string"].decode("ascii"):
        target += "?" + query
    return RedirectResponse(target, status_code=308)
