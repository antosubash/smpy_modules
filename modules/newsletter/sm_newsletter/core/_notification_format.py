"""Localized title and body formatting for Newsletter notifications."""

from __future__ import annotations

from sm_newsletter.core._notification_runtime import localized_text, pause_reason_text

__all__ = ["MAX_BODY", "MAX_TITLE", "build_title", "clip", "failed_body", "sent_body"]

MAX_TITLE = 200
MAX_BODY = 2000


def clip(text: str, limit: int) -> str:
    """Strip NUL bytes and outer whitespace, clipping to ``limit`` with a trailing ellipsis."""
    cleaned = text.replace("\0", "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def build_title(title_key: str, fallback_key: str, name: str, *, locale: str) -> str:
    """Build and clip a localized campaign notification title."""
    clean_name = name.replace("\0", "").strip()
    raw = (
        localized_text("notifications", title_key, locale=locale, name=clean_name)
        if clean_name
        else localized_text("notifications", fallback_key, locale=locale)
    )
    return clip(raw, MAX_TITLE)


def sent_body(
    *, recipient_count: int, sent_count: int, unsuccessful_count: int, locale: str
) -> str:
    """Build a localized completion body for ``newsletter.campaign_sent``."""
    if unsuccessful_count > 0:
        return localized_text(
            "notifications",
            "sent_body_with_failures",
            locale=locale,
            sent=sent_count,
            total=recipient_count,
            unsuccessful=unsuccessful_count,
        )
    if sent_count == 0:
        key = "sent_body_none_delivered" if recipient_count > 0 else "sent_body_none_delivered_zero"
        return localized_text("notifications", key, locale=locale, total=recipient_count)
    if recipient_count == 1:
        return localized_text("notifications", "sent_body_one", locale=locale, sent=sent_count)
    return localized_text(
        "notifications",
        "sent_body_other",
        locale=locale,
        sent=sent_count,
        total=recipient_count,
    )


def failed_body(
    *,
    reason_code: str | None,
    unsuccessful_count: int,
    recipient_count: int | None = None,
    locale: str,
) -> str:
    """Build a localized failure or pause body for ``newsletter.campaign_failed``."""
    if reason_code is not None:
        reason = pause_reason_text(reason_code, locale=locale)
        if reason is not None:
            return localized_text("notifications", "paused_body", locale=locale, reason=reason)
        return localized_text("notifications", "paused_body_fallback", locale=locale)
    if (
        unsuccessful_count > 0
        and recipient_count is not None
        and recipient_count > unsuccessful_count
    ):
        return localized_text(
            "notifications",
            "failed_body_partial_zero_sent",
            locale=locale,
            unsuccessful=unsuccessful_count,
            total=recipient_count,
        )
    if unsuccessful_count == 1:
        return localized_text("notifications", "failed_body_one", locale=locale)
    if unsuccessful_count > 1:
        return localized_text(
            "notifications", "failed_body_other", locale=locale, unsuccessful=unsuccessful_count
        )
    return localized_text("notifications", "failed_body_generic", locale=locale)
