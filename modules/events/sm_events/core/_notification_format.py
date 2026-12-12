"""Message formatting, sanitization, dedupe keys and link resolution for Events notifications."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from sm_events.core import constants
from sm_events.models import Calendar, Event, EventText, Visibility
from sm_events.registration.availability import (
    RegistrationEvent,
    ResolvedOccurrence,
    choose_text,
    registration_event,
)
from sm_events.reminders import formatting, strings
from sm_events.web.endpoints.public import _urls

__all__ = [
    "MAX_BODY",
    "MAX_DEDUPE_KEY",
    "MAX_RECIPIENTS",
    "MAX_TITLE",
    "clean",
    "dedupe_key",
    "follower_body",
    "follower_title",
    "format_changed_body",
    "msg",
    "registration_copy",
    "title_and_link",
]

MAX_RECIPIENTS: Final = 500
MAX_TITLE: Final = 200
MAX_BODY: Final = 2000
MAX_DEDUPE_KEY: Final = 128
_MSG_SECTION: Final = "notifications.messages"


def clean(text: str, limit: int) -> str:
    return text.replace("\0", "")[:limit]


def dedupe_key(*parts: str) -> str:
    raw = ":".join(parts)
    if len(raw) <= MAX_DEDUPE_KEY:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"{raw[: MAX_DEDUPE_KEY - len(digest) - 1]}:{digest}"


def msg(key: str, locale: str, **params: Any) -> str:
    return strings.text(key, locale, section=_MSG_SECTION, **params)


def format_changed_body(
    title: str,
    changed: set[str] | frozenset[str],
    *,
    locale: str,
    original_start: datetime | None,
    reinstated: bool,
    restored: bool,
) -> str:
    if original_start is not None:
        if reinstated:
            return msg("occurrence_reinstated", locale, title=title)
        if restored:
            return msg("occurrence_restored", locale, title=title)
        return msg("occurrence_rescheduled", locale, title=title)
    if reinstated:
        return msg("changed_body_reinstated", locale, title=title)
    parts = [
        msg(f"field_{leaf}", locale)
        for fields, leaf in constants.NOTIF_CHANGE_GROUPS
        if changed & fields
    ]
    if not parts:
        return msg("changed_body", locale, title=title)
    summary = (
        parts[0]
        if len(parts) == 1
        else msg("list_and", locale, head=", ".join(parts[:-1]), last=parts[-1])
    )
    return msg("changed_body_fields", locale, title=title, summary=summary)


def title_and_link(
    event: Event,
    *,
    calendar: Calendar | None,
    texts: Mapping[str, EventText],
    locale: str,
    occurrence_start: datetime | None = None,
) -> tuple[str, str]:
    chosen = choose_text(texts, locale) if texts else None
    title = (chosen.title.strip() if chosen is not None and chosen.title else "") or msg(
        "fallback_title", locale
    )
    if (
        calendar is not None
        and calendar.visibility == Visibility.PUBLIC.value
        and chosen is not None
        and chosen.slug
    ):
        day = (
            occurrence_start.astimezone(formatting.zone_of(event.timezone)).date()
            if occurrence_start is not None and event.rrule
            else None
        )
        return title, _urls.event_path(chosen.slug, chosen.locale, day)
    return title, f"{constants.EDITOR_URL}/{event.id}"


def follower_title(
    title_key: str,
    title: str,
    *,
    event: Event,
    locale: str,
    original_start: datetime | None,
) -> str:
    if original_start is not None and title_key == "cancelled_title":
        day = original_start.astimezone(formatting.zone_of(event.timezone)).date().isoformat()
        return msg("occurrence_cancelled_title", locale, title=title, date=day)
    return msg(title_key, locale, title=title)


def follower_body(
    title: str,
    *,
    changed: set[str] | frozenset[str] | None,
    locale: str,
    original_start: datetime | None,
    reinstated: bool,
    restored: bool,
) -> str:
    if changed is not None:
        return format_changed_body(
            title,
            changed,
            locale=locale,
            original_start=original_start,
            reinstated=reinstated,
            restored=restored,
        )
    if original_start is not None:
        return msg("occurrence_cancelled", locale, title=title)
    return msg("cancelled_body", locale, title=title)


async def registration_copy(
    db: Any,
    event: Event,
    *,
    locale: str,
    occurrence: ResolvedOccurrence,
    event_info: RegistrationEvent | None,
) -> tuple[str, str, str]:
    info = event_info
    if info is None:
        async with db.begin_nested():
            info = await registration_event(db, event, occurrence, locale)
    body = msg("registration_body_when", locale, title=info.title, when=info.when_text)
    return msg("registration_title", locale, title=info.title), body, info.page_path
