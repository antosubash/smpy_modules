"""Resolve a public registration reference afresh, without following renamed slugs."""

from __future__ import annotations

import uuid
from typing import Any

from sm_events.content.public_read import calendar_by_slug, event_by_slug
from sm_events.core.tenancy import tenant_scope
from sm_events.registration import args
from sm_events.registration.occurrence import load_resolved


async def resolve_public(
    db: Any,
    *,
    tenant_id: str,
    calendar_slug: str,
    event_slug: str,
    occurrence: str,
    locale: str,
) -> tuple[uuid.UUID, str] | None:
    """Internal identity for a current public slug and original UTC stamp (empty for a one-off).
    Missing, renamed, unpublished, private or invalid references all return ``None``.
    """
    with tenant_scope(tenant_id):
        calendar = await calendar_by_slug(db, calendar_slug)
        found = await event_by_slug(db, locale, event_slug)
        if calendar is None or found is None or found[0].calendar_id != calendar.id:
            return None
        event, _ = found
        if occurrence:
            try:
                args.parse_stamp(occurrence)
            except ValueError:
                return None
        key = f"{event.id}:{occurrence}" if occurrence else str(event.id)
        resolved = await load_resolved(db, event, key)
        return None if resolved is None else (event.id, resolved.key)
