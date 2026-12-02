"""Best-effort writer for ``ai_usage_events``."""

from __future__ import annotations

import logging
from typing import Any

from simple_module_db import tenant_context
from simple_module_db.models.listeners import current_tenant_id

from sm_ai.core.constants import SLOT_CHAT
from sm_ai.core.tenancy import DEFAULT_TENANT, valid_tenant
from sm_ai.models.usage import AiUsageEvent

logger = logging.getLogger(__name__)

_MAX_STR_128 = 128
_MAX_STR_32 = 32


def _clamp_str(value: str | None, limit: int, default: str = "") -> str:
    raw = (value or default).strip()
    return raw[:limit] if len(raw) > limit else raw


def _clamp_int(value: int | None) -> int:
    if value is None:
        return 0
    return max(0, int(value))


async def record_usage(
    *,
    source: str,
    tier: str = SLOT_CHAT,
    model_name: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
    outcome: str = "ok",
    tenant_id: str | None = None,
    billing_subject: str | None = None,
    session_factory: Any = None,
) -> bool:
    """Write one :class:`AiUsageEvent` row in an independent short session.

    Best-effort: never raises to break the caller. Skips cleanly and returns
    ``False`` when no callable ``session_factory`` is available (e.g. unit
    tests running without a database).
    """
    from sm_ai.core import services

    factory = session_factory if callable(session_factory) else services.current_session_factory()
    if not callable(factory):
        return False

    raw_tenant = tenant_id or current_tenant_id.get() or DEFAULT_TENANT
    eff_tenant = raw_tenant if valid_tenant(raw_tenant) else DEFAULT_TENANT
    eff_subject = billing_subject if billing_subject is not None else eff_tenant

    event = AiUsageEvent(
        tenant_id=eff_tenant,
        billing_subject=_clamp_str(eff_subject, _MAX_STR_128),
        source=_clamp_str(source, _MAX_STR_128),
        tier=_clamp_str(tier, _MAX_STR_32, SLOT_CHAT),
        model_name=_clamp_str(model_name, _MAX_STR_128),
        input_tokens=_clamp_int(input_tokens),
        output_tokens=_clamp_int(output_tokens),
        latency_ms=_clamp_int(latency_ms),
        outcome=_clamp_str(outcome, _MAX_STR_32, "ok"),
    )

    try:
        with tenant_context(eff_tenant):
            async with factory() as session:
                session.add(event)
                await session.commit()
        return True
    except Exception as exc:
        logger.warning("ai.usage: failed to record usage event (%s)", type(exc).__name__)
        return False
