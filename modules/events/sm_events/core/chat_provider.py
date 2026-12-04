"""Optional ``simple_module_chat`` provider for Events.

Registers read tools (gated by ``events.view``) and a HITL-gated draft-event
creation tool (gated by ``events.edit``) when ``simple_module_chat`` and
``simple_module_ai`` are installed. Exposes event metadata and aggregate
capacity/registration counts ONLY — never attendee names, emails, or rows.
"""

from __future__ import annotations

import html
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI
from simple_module_core.access.resources import ResourcePrincipal
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_events.calendar import calendars as calendar_service
from sm_events.content import events_write, listing
from sm_events.core import constants
from sm_events.core import locales as event_locales
from sm_events.core.access.events import load_event
from sm_events.core.access.rights import calendar_rights_many, writable_calendar
from sm_events.core.errors import EventsError
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Calendar, Event, EventText, RegistrationCount
from sm_events.models.enums import EVENT_STATUSES
from sm_events.web.schemas.events_in import EventCreate, TimesIn
from sm_events.web.schemas.texts import TextIn

if TYPE_CHECKING:
    from pydantic_ai import RunContext
    from sm_chat.contracts import ChatContext, ChatProvider
else:
    try:
        from pydantic_ai import RunContext
        from sm_chat.contracts import ChatContext, ChatProvider
    except ImportError:  # pragma: no cover - optional [chat] extra absent
        RunContext = Any
        ChatContext = Any
        ChatProvider = Any

PROVIDER_ID = "events"
PROVIDER_TITLE = "Events"
_MAX_DESC_CHARS = 3_000
_MAX_LIMIT = 50
_VALID_STATUSES = (*EVENT_STATUSES, constants.STATUS_SCHEDULED)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_INSTRUCTIONS = (
    "You can inspect Events schedules, descriptions, and aggregate capacity/registration "
    "counts, and propose new DRAFT events. You can never publish, cancel, or delete events, "
    "and you have no access to attendee names, emails, or individual registrations. "
    "Always include the clickable admin_url when referring to a specific event."
)


def _require_ctx(ctx: RunContext[ChatContext]) -> tuple[AsyncSession, str, ResourcePrincipal]:
    ai = ctx.deps.ai_context
    if ai.session is None or not ai.tenant_id:
        raise RuntimeError("Events chat tools require an active database session and tenant_id.")
    who = ResourcePrincipal(
        user_id=ai.user_id,
        permissions=frozenset(ai.permissions),
        roles=frozenset(ai.roles),
        tenant_id=ai.tenant_id,
    )
    return ai.session, ai.tenant_id, who


def _parse_iso_dt(raw: str, field: str) -> datetime:
    if not (cleaned := raw.strip()):
        raise ValueError(f"{field} must not be empty.")
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid ISO-8601 datetime for {field}: {raw!r}") from exc
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _to_wall_clock(dt: datetime, tz_name: str) -> str:
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = UTC
    return dt.astimezone(tz).strftime("%Y-%m-%dT%H:%M:%S")


async def _load_texts_and_counts(
    db: AsyncSession, event_ids: list[uuid.UUID], locale: str
) -> tuple[dict[uuid.UUID, EventText], dict[uuid.UUID, int]]:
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


async def _pick_calendar(
    db: AsyncSession, who: ResourcePrincipal, calendar_id: str | None
) -> Calendar | None:
    if calendar_id and calendar_id.strip():
        return await writable_calendar(db, who, uuid.UUID(calendar_id.strip()))
    cals = await calendar_service.list_calendars(db, who)
    rights = await calendar_rights_many(db, who, cals)
    return next((c for c in cals if rights[c.id].write_events), None)


def _serialize_event(
    event: Event, text: EventText | None, reg_count: int, *, detail: bool = False
) -> dict[str, Any]:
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


def build_chat_provider() -> ChatProvider:
    """Build the Events ``ChatProvider`` descriptor."""
    from pydantic_ai.toolsets import FunctionToolset
    from sm_ai.contracts import ToolPolicy
    from sm_chat.contracts import ChatSuggestedPrompt

    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def list_events(
        ctx: RunContext[ChatContext],
        status: str | None = None,
        upcoming_only: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List visible events with schedule, location, status, and aggregate seat counts."""
        db, tenant_id, who = _require_ctx(ctx)
        clean_status = status.strip().lower() if status and status.strip() else None
        if clean_status is not None and clean_status not in _VALID_STATUSES:
            valid = ", ".join(_VALID_STATUSES)
            raise ValueError(f"Invalid event status {status!r}. Valid values: {valid}.")
        filters = listing.EventFilters(
            status=clean_status, start=datetime.now(UTC) if upcoming_only else None
        )
        locale = ctx.deps.locale or "en"
        page_size = 20 if limit <= 0 else min(limit, _MAX_LIMIT)
        with tenant_scope(tenant_id):
            rows, _ = await listing.list_events(db, who, filters, page=1, page_size=page_size)
            texts, counts = await _load_texts_and_counts(db, [e.id for e in rows], locale)
        return [_serialize_event(e, texts.get(e.id), counts.get(e.id, 0)) for e in rows]

    @toolset.tool
    async def get_event(ctx: RunContext[ChatContext], event_id: str) -> dict[str, Any]:
        """Return event metadata, description summary, and aggregate capacity/registration count."""
        db, tenant_id, who = _require_ctx(ctx)
        try:
            eid = uuid.UUID(event_id.strip())
        except ValueError:
            return {"error": f"Invalid event_id: {event_id!r}"}
        locale = ctx.deps.locale or "en"
        with tenant_scope(tenant_id):
            try:
                event, _ = await load_event(db, who, eid)
            except EventsError:
                return {"error": "Event not found"}
            texts, counts = await _load_texts_and_counts(db, [event.id], locale)
        return _serialize_event(event, texts.get(event.id), counts.get(event.id, 0), detail=True)

    @toolset.tool
    async def create_draft_event(
        ctx: RunContext[ChatContext],
        title: str,
        starts_at: str,
        ends_at: str | None = None,
        location: str = "",
        description: str = "",
        calendar_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new DRAFT event (never published)."""
        db, tenant_id, who = _require_ctx(ctx)
        start_dt = _parse_iso_dt(starts_at, "starts_at")
        end_dt = (
            _parse_iso_dt(ends_at, "ends_at")
            if ends_at and ends_at.strip()
            else start_dt + timedelta(hours=1)
        )
        if end_dt <= start_dt:
            raise ValueError("ends_at must be after starts_at.")
        supported = event_locales.supported()
        default_locale = supported[0]
        req = (ctx.deps.locale or default_locale).strip() or default_locale
        target = req if req in supported else default_locale
        with tenant_scope(tenant_id):
            try:
                cal = await _pick_calendar(db, who, calendar_id)
            except ValueError:
                return {"error": f"Invalid calendar_id: {calendar_id!r}"}
            if cal is None:
                return {"error": "No writable calendar available."}
            tz = cal.default_timezone or "UTC"
            desc_html = f"<p>{html.escape(description.strip())}</p>" if description.strip() else ""
            entry = TextIn(title=title.strip(), description=desc_html)
            texts_in = {default_locale: entry, target: entry}
            start_wc, end_wc = _to_wall_clock(start_dt, tz), _to_wall_clock(end_dt, tz)
            times = TimesIn(all_day=False, timezone=tz, start=start_wc, end=end_wc)
            payload = EventCreate(
                calendar_id=cal.id, times=times, venue_name=location.strip() or None, texts=texts_in
            )
            event = await events_write.create_event(db, who, payload, locales=supported)
            texts, _ = await _load_texts_and_counts(db, [event.id], target)
        text = texts.get(event.id)
        return {
            "id": str(event.id),
            "title": text.title if text else title.strip(),
            "slug": text.slug if text else "",
            "status": "draft",
            "starts_at": event.starts_at.isoformat(),
            "ends_at": event.ends_at.isoformat(),
            "admin_url": f"{constants.VIEW_PREFIX}/edit/{event.id}",
        }

    read_policy = ToolPolicy(permissions=(constants.PERM_VIEW,))
    draft_policy = ToolPolicy(
        permissions=(constants.PERM_EDIT,),
        requires_approval=True,
        approval_metadata={"module": PROVIDER_ID, "action": "create_draft_event"},
    )
    return ChatProvider(
        id=PROVIDER_ID,
        title=PROVIDER_TITLE,
        instructions=_INSTRUCTIONS,
        toolset=toolset,
        policies={
            "list_events": read_policy,
            "get_event": read_policy,
            "create_draft_event": draft_policy,
        },
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="events.upcoming",
                label="What upcoming events are scheduled?",
                prompt="What upcoming events are scheduled?",
                required_permissions=(constants.PERM_VIEW,),
            ),
            ChatSuggestedPrompt(
                id="events.draft_event",
                label="Create a draft event",
                prompt="Help me create a draft event.",
                required_permissions=(constants.PERM_VIEW, constants.PERM_EDIT),
            ),
        ),
    )


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the Events chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(), replace=True)
