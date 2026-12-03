"""Guarded access to the optional ``sm_ai.contracts`` surface.

``simple_module_ai`` is an optional extra. Every import goes through
``sm_ai.contracts`` at call time (never ``sm_ai.<internal>``), and
``AiCallError`` is mapped to ``HTTPException`` so ``RequiresAiRequest`` refunds
the billing charge whenever the call fails.
"""

from __future__ import annotations

import importlib
from importlib.util import find_spec
from typing import Any

from fastapi import Depends, HTTPException

_AI_PACKAGE = "sm_ai"
_AI_CONTRACTS = "sm_ai.contracts"

_ERROR_STATUS: dict[str, int] = {
    "ai_not_configured": 503,
    "quota_exceeded": 402,
    "invalid_output": 502,
    "ai_error": 502,
}


def ai_available() -> bool:
    """Whether ``simple_module_ai`` is installed in this environment."""
    try:
        return find_spec(_AI_PACKAGE) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _load_contracts() -> Any | None:
    if not ai_available():
        return None
    try:
        return importlib.import_module(_AI_CONTRACTS)
    except ImportError:
        return None


async def _unmetered() -> None:
    return None


def ai_request_dependency() -> Any:
    """FastAPI dependency that meters one AI request when ``sm_ai`` is installed.

    ``RequiresAiRequest()`` already returns a ``Depends(...)`` object, so callers
    assign this directly as a parameter default (``charge: Any = ai_request_dependency()``).
    When ``sm_ai`` is absent, falls back to a no-op dependency so routes still mount.
    """
    contracts = _load_contracts()
    if contracts is None:
        return Depends(_unmetered)
    return contracts.RequiresAiRequest()


async def call_fast[Output](
    instruction: str,
    output_type: type[Output],
    *,
    source: str,
    request_charge: Any,
    temperature: float | None = 0.4,
) -> tuple[Output, str]:
    """Run one metered ``fast``-tier structured AI call.

    Maps ``AiCallError`` (and missing ``sm_ai``) to ``HTTPException`` so
    ``RequiresAiRequest`` refunds the charge on failure.
    """
    contracts = _load_contracts()
    if contracts is None:
        raise HTTPException(status_code=503, detail="ai_not_configured")
    try:
        result = await contracts.call(
            instruction,
            output_type,
            tier="fast",
            temperature=temperature,
            source=source,
            request_charge=request_charge,
        )
    except contracts.AiCallError as exc:
        status_code = _ERROR_STATUS.get(exc.code, 502)
        raise HTTPException(status_code=status_code, detail=exc.code) from exc
    return result.output, result.model_name
