"""The dispatcher's bookkeeping around delivery (rulings S7, S12, S14).

- :func:`sending_campaigns`: every tenant's ``sending`` campaigns, oldest
  started first, the order the budget is spent in.
- :func:`any_due`: whether any tenant's ``sending`` campaign has a row the
  next delivery would take now (the test of :func:`~.rows.next_row`), so a
  tick with every row waiting out its backoff opens no relay connection.
- :func:`recover_expired`: a ``sending`` row whose lease ran out belongs to a
  sender that died between its reservation and its result (S7). It ends
  ``failed/outcome_unknown`` and its ``pending`` attempt ``unknown``: never
  resent, and the attempt still counts against the budget.
- :func:`finish_done`: ``sending -> sent`` once no row is ``queued`` or
  ``sending`` (a row waiting for its retry is still ``queued``).
- :func:`pause_all_sending`: a relay that refuses the login pauses every
  ``sending`` campaign of every tenant (S12).
- :func:`pause_insecure`: on the ``smtp`` transport, every ``sending``
  campaign whose stored snapshot has a base that is not ``https://`` (or no
  ``content_base``) pauses with ``https_required`` before the relay session
  opens: scheduling checked the transport configured *then* (A6).

The enumerations are deliberate cross-tenant reads of ``(tenant_id, id)``
pairs, under the framework's ``all_tenants()``. Each campaign's writes then run
in its own tenant scope, in a fresh session finished with ``finalize_session``,
and every Core statement pins ``tenant_id``.
"""

from __future__ import annotations

from datetime import datetime

from simple_module_db import finalize_session, mark_written
from simple_module_db.scoping.tenancy import all_tenants
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from sm_newsletter.campaigns.lifecycle import SENDING
from sm_newsletter.core import constants, tenancy
from sm_newsletter.core.notifications import notify_campaign_finished
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign, CampaignRender, Send, SendAttempt
from sm_newsletter.sending import rows
from sm_newsletter.sending.ledger import SessionFactory

__all__ = [
    "any_due",
    "finish_done",
    "pause_all_sending",
    "pause_insecure",
    "recover_expired",
    "sending_campaigns",
    "tenant_pairs",
]

Pairs = list[tuple[str, int]]

SENT = "sent"
RECOVERED_DETAIL = "The sender stopped before recording the relay's answer"
_CAMPAIGN = Campaign.__table__  # ty: ignore[unresolved-attribute]
_SEND = Send.__table__  # ty: ignore[unresolved-attribute]
_ATTEMPT = SendAttempt.__table__  # ty: ignore[unresolved-attribute]
_RENDER = CampaignRender.__table__  # ty: ignore[unresolved-attribute]
_OPEN = (rows.QUEUED, SENDING)  # rows that keep a campaign from finishing


async def tenant_pairs(factory: SessionFactory, stmt: Select) -> Pairs:
    """Run a ``(tenant_id, id)`` enumeration across every tenant."""
    with all_tenants():
        async with factory() as session:
            found = (await session.execute(tenancy.all_tenants(stmt))).all()
            await finalize_session(session)
    return [(str(tenant), int(cid)) for tenant, cid in found]


async def sending_campaigns(factory: SessionFactory) -> Pairs:
    """Every tenant's ``sending`` campaigns, oldest started first."""
    stmt = (
        select(_CAMPAIGN.c.tenant_id, _CAMPAIGN.c.id)
        .where(_CAMPAIGN.c.status == SENDING)
        .order_by(_CAMPAIGN.c.started_at, _CAMPAIGN.c.id)
    )
    return await tenant_pairs(factory, stmt)


async def any_due(factory: SessionFactory, *, now: datetime) -> bool:
    """Whether a ``sending`` campaign of any tenant has a ``queued`` row due at
    ``now`` (no ``retry_at``, or past it)."""
    stmt = (
        select(_SEND.c.tenant_id, _SEND.c.id)
        .join(
            _CAMPAIGN,
            (_CAMPAIGN.c.tenant_id == _SEND.c.tenant_id) & (_CAMPAIGN.c.id == _SEND.c.campaign_id),
        )
        .where(
            _CAMPAIGN.c.status == SENDING,
            _SEND.c.status == rows.QUEUED,
            or_(_SEND.c.retry_at.is_(None), _SEND.c.retry_at <= now),
        )
        .limit(1)
    )
    return bool(await tenant_pairs(factory, stmt))


async def recover_expired(factory: SessionFactory, *, now: datetime) -> int:
    """S7: expired ``sending`` rows -> ``failed/outcome_unknown``; how many."""
    stmt = (
        select(_SEND.c.tenant_id, _SEND.c.id)
        .where(_SEND.c.status == SENDING, _SEND.c.lease_until < now)
        .order_by(_SEND.c.id)
    )
    recovered = 0
    for tenant, send_id in await tenant_pairs(factory, stmt):
        with tenant_scope(tenant):
            async with factory() as session:
                recovered += await _recover(session, tenant, send_id, now)
                await finalize_session(session)
    return recovered


async def _recover(session: AsyncSession, tenant: str, send_id: int, now: datetime) -> int:
    moved = (
        await session.execute(
            update(_SEND)
            .where(
                _SEND.c.id == send_id,
                _SEND.c.tenant_id == tenant,
                _SEND.c.status == SENDING,
                _SEND.c.lease_until < now,
            )
            .values(
                status="failed",
                error_kind=constants.ERROR_OUTCOME_UNKNOWN,
                last_error=RECOVERED_DETAIL,
                lease_until=None,
                retry_at=None,
                attempts=_SEND.c.attempts + 1,
            )
            .returning(_SEND.c.campaign_id)
        )
    ).scalar_one_or_none()
    mark_written(session)
    if moved is None:
        return 0
    await session.execute(
        update(_ATTEMPT)
        .where(
            _ATTEMPT.c.tenant_id == tenant,
            _ATTEMPT.c.send_id == send_id,
            _ATTEMPT.c.outcome == "pending",
        )
        .values(outcome="unknown", detail=RECOVERED_DETAIL)
    )
    await rows.bump(session, tenant_id=tenant, campaign_id=moved, failed_count=1)
    return 1


async def finish_done(factory: SessionFactory, *, now: datetime) -> int:
    """``sending -> sent`` for each campaign with no ``queued``/``sending`` row."""
    finished = 0
    for tenant, campaign_id in await sending_campaigns(factory):
        open_rows = exists().where(
            _SEND.c.tenant_id == tenant,
            _SEND.c.campaign_id == campaign_id,
            _SEND.c.status.in_(_OPEN),
        )
        stmt = (
            update(_CAMPAIGN)
            .where(
                _CAMPAIGN.c.id == campaign_id,
                _CAMPAIGN.c.tenant_id == tenant,
                _CAMPAIGN.c.status == SENDING,
                ~open_rows,
            )
            .values(
                status=SENT,
                finished_at=now,
                updated_at=now,
                revision=_CAMPAIGN.c.revision + 1,
            )
            .returning(
                _CAMPAIGN.c.name,
                _CAMPAIGN.c.created_by,
                _CAMPAIGN.c.revision,
                _CAMPAIGN.c.recipient_count,
                _CAMPAIGN.c.sent_count,
                _CAMPAIGN.c.failed_count,
                _CAMPAIGN.c.bounced_count,
                _CAMPAIGN.c.list_type_key,
            )
        )
        with tenant_scope(tenant):
            async with factory() as session:
                row = (await session.execute(stmt)).first()
                mark_written(session)
                await finalize_session(session)
        if row is not None:
            finished += 1
            (
                name,
                created_by,
                revision,
                recipient_count,
                sent_count,
                failed_count,
                bounced_count,
                list_type_key,
            ) = row
            await notify_campaign_finished(
                tenant_id=tenant,
                campaign_id=campaign_id,
                name=str(name),
                author_id=created_by,
                revision=int(revision),
                recipient_count=int(recipient_count),
                sent_count=int(sent_count),
                failed_count=int(failed_count),
                bounced_count=int(bounced_count),
                list_type_key=str(list_type_key),
                session_factory=factory,
            )
    return finished


async def pause_all_sending(
    factory: SessionFactory,
    *,
    code: str,
    detail: str,
    now: datetime,
    exclude_keila: bool = False,
) -> int:
    """Pause every tenant's ``sending`` campaigns with ``code``; how many moved."""
    if not exclude_keila:
        return await _pause(factory, await sending_campaigns(factory), code, detail, now)
    stmt = (
        select(_CAMPAIGN.c.tenant_id, _CAMPAIGN.c.id)
        .where(
            _CAMPAIGN.c.status == SENDING,
            _CAMPAIGN.c.list_type_key != constants.KEILA_LIST_KEY,
        )
        .order_by(_CAMPAIGN.c.started_at, _CAMPAIGN.c.id)
    )
    return await _pause(factory, await tenant_pairs(factory, stmt), code, detail, now)


async def pause_insecure(
    factory: SessionFactory, *, now: datetime, keila_only: bool = False
) -> int:
    """Pause (``https_required``) every tenant's ``sending`` campaigns whose
    snapshot is not ``https://`` on both bases; how many moved."""
    insecure = [
        ~func.lower(_RENDER.c[column]).startswith("https://")
        for column in ("content_base", "public_base")
    ]
    stmt = (
        select(_CAMPAIGN.c.tenant_id, _CAMPAIGN.c.id)
        .join(
            _RENDER,
            (_RENDER.c.tenant_id == _CAMPAIGN.c.tenant_id)
            & (_RENDER.c.campaign_id == _CAMPAIGN.c.id),
        )
        .where(_CAMPAIGN.c.status == SENDING, or_(*insecure))
        .order_by(_CAMPAIGN.c.id)
    )
    if keila_only:
        stmt = stmt.where(_CAMPAIGN.c.list_type_key == constants.KEILA_LIST_KEY)
    pairs = await tenant_pairs(factory, stmt)
    return await _pause(factory, pairs, constants.PAUSE_HTTPS_REQUIRED, "", now)


async def _pause(
    factory: SessionFactory, pairs: Pairs, code: str, detail: str, now: datetime
) -> int:
    paused = 0
    for tenant, campaign_id in pairs:
        with tenant_scope(tenant):
            async with factory() as session:
                moved = await rows.pause_campaign(
                    session,
                    tenant_id=tenant,
                    campaign_id=campaign_id,
                    code=code,
                    detail=detail,
                    now=now,
                )
                await finalize_session(session)
        paused += int(moved)
    return paused
