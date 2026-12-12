"""The freeze fence (amendments A1, A2): one owner per campaign, for one generation.

:func:`claim_freeze` takes the freeze with a conditional ``UPDATE``
(``freeze_owner``/``freeze_until``, on the ``freeze_gen`` it read, only when
nobody holds a live claim); :func:`hold_freeze` renews it, and every write a
freezer makes is conditional on it (:func:`held`). ``schedule``,
``unschedule`` and a cancel from ``scheduled`` bump the generation and release
the claim (``campaigns.lifecycle``), so an old freezer matches nothing.

Also the due-campaign enumeration, the one cross-tenant read of freezing.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from simple_module_db import mark_written
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.campaigns.lifecycle import PAUSED, SCHEDULED, paused_reason
from sm_newsletter.core import constants
from sm_newsletter.core.notifications import schedule_campaign_failed_notification
from sm_newsletter.models import Campaign, CampaignRender
from sm_newsletter.sending.ledger import SessionFactory
from sm_newsletter.sending.upkeep import tenant_pairs

__all__ = [
    "FREEZE_LEASE",
    "FreezeClaim",
    "SessionFactory",
    "claim_freeze",
    "due_campaigns",
    "held",
    "hold_freeze",
    "pause_unavailable",
    "update_campaign",
]

logger = logging.getLogger(__name__)

FREEZE_LEASE = timedelta(minutes=5)

_CAMPAIGN = Campaign.__table__  # ty: ignore[unresolved-attribute]


@dataclass(frozen=True)
class FreezeClaim:
    """A freeze owner for one generation, and that generation's audience: the
    filter terms its render snapshotted at scheduling."""

    owner: str
    gen: int
    list_type_key: str
    audience_filters: list[str]
    content_base: str = ""
    public_base: str = ""
    """The snapshot's bases, read with the generation: :func:`~.freeze.freeze`
    refuses an insecure one on the ``smtp`` transport before writing a page."""


def held(tenant_id: str, campaign_id: int, claim: FreezeClaim) -> list[Any]:
    """The campaign is still scheduled, and this claim still owns its freeze."""
    return [
        Campaign.id == campaign_id,
        Campaign.tenant_id == tenant_id,
        Campaign.status == SCHEDULED,
        Campaign.freeze_owner == claim.owner,
        Campaign.freeze_gen == claim.gen,
    ]


async def update_campaign(session: AsyncSession, where: list[Any], values: dict[str, Any]) -> bool:
    """One conditional Core ``UPDATE`` of the campaign; whether it matched. Never commits."""
    stmt = (
        update(Campaign).where(*where).values(**values).execution_options(synchronize_session=False)
    )
    result = await session.execute(stmt)
    mark_written(session)
    return result.rowcount == 1  # ty: ignore[unresolved-attribute]


async def claim_freeze(
    session: AsyncSession, *, tenant_id: str, campaign_id: int, now: datetime, due_by: datetime
) -> FreezeClaim | None:
    """Take the freeze of a scheduled campaign due by ``due_by`` (the tick's
    cutoff), with a render, that nobody holds (or whose holder's lease ran
    out); ``None`` otherwise. ``now`` is the clock the lease is reckoned from.

    The cutoff is re-checked here, not only in :func:`due_campaigns`: a
    campaign unscheduled and rescheduled for later in between is not due. The
    list and the audience's filters (the render's) come from the same read as
    the generation the ``UPDATE`` pins: they change only on a draft, and leaving ``scheduled``
    bumps the generation, so the claim carries exactly what it claimed.
    Leaves ``revision`` alone; never commits."""
    key = [
        Campaign.id == campaign_id,
        Campaign.tenant_id == tenant_id,
        Campaign.status == SCHEDULED,
        Campaign.scheduled_at <= due_by,
    ]
    render = and_(CampaignRender.tenant_id == tenant_id, CampaignRender.campaign_id == Campaign.id)
    stmt = (
        select(
            Campaign.freeze_gen,
            Campaign.list_type_key,
            CampaignRender.audience_filters,
            CampaignRender.campaign_id,
            CampaignRender.content_base,
            CampaignRender.public_base,
        )
        .select_from(Campaign)
        .outerjoin(CampaignRender, render)
    )
    row = (await session.execute(stmt.where(*key))).first()
    if row is None:
        return None
    gen, list_key, filters, rendered, content_base, public_base = row
    if rendered is None:
        logger.error(
            "newsletter: scheduled campaign %s of %s has no render", campaign_id, tenant_id
        )
        return None
    owner = f"freeze:{secrets.token_hex(8)}"
    claim = FreezeClaim(owner, gen, list_key, list(filters or []), content_base, public_base)
    free = or_(Campaign.freeze_owner.is_(None), Campaign.freeze_until < now)
    values = {"freeze_owner": claim.owner, "freeze_until": now + FREEZE_LEASE}
    taken = await update_campaign(session, [*key, Campaign.freeze_gen == gen, free], values)
    return claim if taken else None


async def hold_freeze(
    session: AsyncSession, claim: FreezeClaim, *, tenant_id: str, campaign_id: int, now: datetime
) -> bool:
    """Renew ``claim``'s lease; whether it still holds. Never commits."""
    where = held(tenant_id, campaign_id, claim)
    return await update_campaign(session, where, {"freeze_until": now + FREEZE_LEASE})


async def due_campaigns(factory: SessionFactory, *, now: datetime) -> list[tuple[str, int]]:
    """Every tenant's scheduled campaigns due by ``now``, oldest first, as
    ``(tenant_id, id)``: a deliberate cross-tenant read of pairs only."""
    stmt = (
        select(_CAMPAIGN.c.tenant_id, _CAMPAIGN.c.id)
        .where(_CAMPAIGN.c.status == SCHEDULED, _CAMPAIGN.c.scheduled_at <= now)
        .order_by(_CAMPAIGN.c.scheduled_at, _CAMPAIGN.c.id)
    )
    return await tenant_pairs(factory, stmt)


async def pause_unavailable(
    session: AsyncSession,
    tenant_id: str,
    campaign_id: int,
    claim: FreezeClaim,
    now: datetime,
    code: str = constants.PAUSE_LIST_UNAVAILABLE,
    *,
    detail: str = "",
) -> None:
    """``scheduled -> paused`` (``list_unavailable``, or ``code`` with ``detail``) if the claim
    holds, releasing it, with ``started_at`` left empty: ``resume`` sends a
    never-started campaign back to ``scheduled`` without a new generation, so
    the next tick can claim it, and ``unschedule`` takes it back to draft."""
    values = {
        "status": PAUSED,
        "paused_reason": paused_reason(code, detail),
        "freeze_owner": None,
        "freeze_until": None,
        "revision": Campaign.revision + 1,
        "updated_at": now,
    }
    moved = await update_campaign(session, held(tenant_id, campaign_id, claim), values)
    if moved:
        await schedule_campaign_failed_notification(
            session, tenant_id=tenant_id, campaign_id=campaign_id, reason_code=code
        )
