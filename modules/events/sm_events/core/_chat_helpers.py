"""Shared helpers and active-screen context resolver for Events chat provider."""

from __future__ import annotations

import html
import re
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from simple_module_core.access.resources import ResourcePrincipal
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_events.calendar import calendars as calendar_service
from sm_events.core import constants
from sm_events.core.access.events import load_event
from sm_events.core.access.rights import calendar_rights_many, writable_calendar
from sm_events.core.errors import EventsError
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Calendar, Event, EventText, RegistrationCount

if TYPE_CHECKING:
    from sm_ai.contracts import AiRequestContext
    from sm_chat.contracts import ChatContext

_MAX_DESC_CHARS = 3_000
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_EVENT_PATH_RE = re.compile(
    rf"^{re.escape(constants.VIEW_PREFIX)}/edit/([0-9a-fA-F-]{{36}})/?$"
)


def principal_for_ai(ai: AiRequestContext) -> ResourcePrincipal:
    """Build an Events ``ResourcePrincipal`` from ``AiRequestContext``."""
    return ResourcePrincipal(
        user_id=ai.user_id,
        permissions=frozenset(ai.permissions),
        roles=frozenset(ai.roles),
        tenant_id=ai.tenant_id,
    )


def parse_iso_dt(raw: str, field: str) -> datetime:
    """Parse an ISO-8601 datetime string, defaulting naive timestamps to UTC."""
    if not (cleaned := raw.strip()):
        raise ValueError(f"{field} must not be empty.")
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid ISO-8601 datetime for {field}: {raw!r}") from exc
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def to_wall_clock(dt: datetime, tz_name: str) -> str:
    """Format a timezone-aware datetime as a wall-clock string in ``tz_name``."""
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = UTC
    return dt.astimezone(tz).strftime("%Y-%m-%dT%H:%M:%S")


async def load_texts_and_counts(
    db: AsyncSession, event_ids: list[uuid.UUID], locale: str
) -> tuple[dict[uuid.UUID, EventText], dict[uuid.UUID, int]]:
    """Batch-load preferred locale texts and aggregate registration counts."""
    if not event_ids:
        return {}, {}
    t_stmt = (
        select(EventText).where(col(EventText.event_id).in_(event_ids)).order_by(col(EventText.id))
    )
    texts: dict[uuid.UUID, EventText] = {}
    for row in (await db.execute(t_stmt)).scalars().all():
        if row.event_id not in texts or row.locale == locale:
            texts[row.event_id] = row
    taken_sum = func.coalesce(func.sum(col(RegistrationCount.taken)), 0)
    c_stmt = (
        select(col(RegistrationCount.event_id), taken_sum)
        .where(col(RegistrationCount.event_id).in_(event_ids))
        .group_by(col(RegistrationCount.event_id))
    )
    return texts, {eid: int(total) for eid, total in (await db.execute(c_stmt)).all()}


async def pick_calendar(
    db: AsyncSession, who: ResourcePrincipal, calendar_id: str | None
) -> Calendar | None:
    """Resolve an explicit writable calendar or pick the first writable calendar."""
    if calendar_id and calendar_id.strip():
        return await writable_calendar(db, who, uuid.UUID(calendar_id.strip()))
    cals = await calendar_service.list_calendars(db, who)
    rights = await calendar_rights_many(db, who, cals)
    return next((c for c in cals if rights[c.id].write_events), None)


def serialize_event(
    event: Event, text: EventText | None, reg_count: int, *, detail: bool = False
) -> dict[str, Any]:
    """Serialize safe event metadata and aggregate counts (no attendee PII)."""
    loc = ", ".join(p.strip() for p in (event.venue_name, event.address) if p and p.strip())
    out: dict[str, Any] = {
        "id": str(event.id),
        "title": text.title if text else "",
        "slug": text.slug if text else "",
        "starts_at": event.starts_at.isoformat(),
        "ends_at": event.ends_at.isoformat(),
        "location": loc,
        "status": event.status,
        "capacity": event.registration_capacity,
        "registration_count": reg_count,
        "admin_url": f"{constants.VIEW_PREFIX}/edit/{event.id}",
    }
    if detail:
        raw_desc = _HTML_TAG_RE.sub(" ", text.description) if text else ""
        desc = _WS_RE.sub(" ", html.unescape(raw_desc)).strip()[:_MAX_DESC_CHARS]
        out.update(
            timezone=event.timezone,
            all_day=event.all_day,
            attendance_mode=event.attendance_mode,
            venue_name=event.venue_name,
            address=event.address,
            summary=text.summary if text else None,
            description=desc,
        )
    return out


async def resolve_event_context(chat_ctx: ChatContext, current_path: str) -> str | None:
    """Resolve active-screen context when viewing or editing an Event."""
    from sm_ai.contracts import ToolPolicy

    match = _EVENT_PATH_RE.match(urlsplit(current_path).path)
    if match is None:
        return None
    try:
        eid = uuid.UUID(match.group(1))
    except ValueError:
        return None
    ai_ctx = chat_ctx.ai_context
    if (
        ai_ctx.session is None
        or not ai_ctx.tenant_id
        or not ToolPolicy(permissions=(constants.PERM_VIEW,)).is_allowed(ai_ctx)
    ):
        return None
    who = principal_for_ai(ai_ctx)
    locale = chat_ctx.locale or "en"
    with tenant_scope(ai_ctx.tenant_id):
        try:
            event, _ = await load_event(ai_ctx.session, who, eid)
        except EventsError:
            return None
        texts, _ = await load_texts_and_counts(ai_ctx.session, [event.id], locale)
    text = texts.get(event.id)
    title = text.title if text else ""
    slug = text.slug if text else ""
    return (
        f"The user is currently viewing Event {title!r} "
        f"(event_id={event.id}, slug={slug!r}, status={event.status})."
    )
