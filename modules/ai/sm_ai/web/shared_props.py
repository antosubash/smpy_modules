"""Signed-in pages can gate their AI controls without reading connection settings."""

from __future__ import annotations

from fastapi import Request
from simple_module_hosting.auth.token_guard import is_token_principal

from sm_ai.contracts.status import AiStatus, status


def ai_shared_props(request: Request) -> dict[str, AiStatus]:
    user = getattr(request.state, "user", None)
    if user is None or is_token_principal(user):
        return {}
    return {"ai": status()}
