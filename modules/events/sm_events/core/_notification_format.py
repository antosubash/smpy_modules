"""Message formatting, sanitization, dedupe keys and link resolution for Events notifications."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Final

from sm_events.core import constants
from sm_events.models import Calendar, Event, EventText, Visibility
from sm_events.registration.availability import ResolvedOccurrence, choose_text, registration_event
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
    date_param: date | None = None,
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
        day = date_param or (
            occurrence_start.astimezone(formatting.zone_of(event.timezone)).date()
            if occurrence_start is not None and event.rrule
            else None
        )
        return title, _urls.event_path(chosen.slug, chosen.locale, day)
    return title, f"{constants.EDITOR_URL}/{event.id}"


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
    occurrence: ResolvedOccurrence | None,
    title: str | None,
    page_path: str | None,
    when_text: str | None,
) -> tuple[str, str, str]:
    from sqlalchemy import select
    from sqlmodel import col

    from sm_events.content.texts import texts_of

    r_title, r_link, r_when = title, page_path, when_text
    if not r_title or not r_link:
        async with db.begin_nested():
            if occurrence is not None:
                built = await registration_event(db, event, occurrence, locale)
                r_title, r_link, r_when = (
                    r_title or built.title,
                    r_link or built.page_path,
                    r_when or built.when_text,
                )
            else:
                cal = (
                    await db.execute(select(Calendar).where(col(Calendar.id) == event.calendar_id))
                ).scalar_one_or_none()
                texts = (await texts_of(db, [event.id]))[event.id]
                t_fb, l_fb = title_and_link(event, calendar=cal, texts=texts, locale=locale)
                r_title, r_link = r_title or t_fb, r_link or l_fb
    body = (
        msg("registration_body_when", locale, title=r_title, when=r_when)
        if r_when
        else msg("registration_body", locale, title=r_title)
    )
    return msg("registration_title", locale, title=r_title), body, r_link
