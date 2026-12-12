"""Localized message formatting and dedupe keys for billing notifications."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from importlib import resources
from typing import TYPE_CHECKING, Any, Final

from sm_billing.core import constants as c
from sm_billing.metering.periods import as_utc

if TYPE_CHECKING:
    from fastapi import FastAPI

    from sm_billing.models import Subscription

_DEFAULT_LOCALE: Final = "en"
DEDUPE_KEY_MAX: Final = 128


@dataclass(frozen=True)
class NotificationPayload:
    kind: str
    title: str
    body: str
    dedupe_key: str


@dataclass(frozen=True)
class Transitions:
    """Notification-worthy transitions between the previous and current subscription."""

    payment_failed: bool = False
    canceled: bool = False
    scheduled_end: bool = False

    @property
    def any(self) -> bool:
        return self.payment_failed or self.canceled or self.scheduled_end

    @property
    def needs_plan_name(self) -> bool:
        return self.canceled or self.scheduled_end


@cache
def _supported_locales() -> frozenset[str]:
    folder = resources.files("sm_billing") / "locales"
    return frozenset(
        entry.name.removesuffix(".json")
        for entry in folder.iterdir()
        if entry.name.endswith(".json")
    )


@cache
def _bundled_catalogue(locale: str) -> dict[str, Any]:
    path = resources.files("sm_billing") / "locales" / f"{locale}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize_locale(raw: str | None) -> str:
    if not raw:
        return _DEFAULT_LOCALE
    cleaned = raw.strip().lower().replace("_", "-")
    supported = _supported_locales()
    if cleaned in supported:
        return cleaned
    primary = cleaned.split("-", 1)[0]
    return primary if primary in supported else _DEFAULT_LOCALE


def notification_locale(app: FastAPI) -> str:
    """Resolve the active locale for billing notifications from host settings (default ``en``)."""
    settings = getattr(getattr(app.state, "sm", None), "settings", None)
    app_loc = getattr(settings, "i18n_default_locale", None)
    return _normalize_locale(str(app_loc) if app_loc else None)


def _format_template(template: str, params: dict[str, Any]) -> str | None:
    if not params:
        return template
    try:
        return template.format(**params)
    except (KeyError, ValueError):
        return None


def localized_text(app: FastAPI, key: str, *, locale: str, **params: Any) -> str:
    """Resolve ``billing.notifications.<key>`` via the host i18n registry with bundled fallback."""
    lang = _normalize_locale(locale)
    full_key = f"{c.LOCALE_NAMESPACE}.notifications.{key}"
    registry = getattr(getattr(app.state, "sm", None), "i18n_registry", None)
    for candidate in dict.fromkeys((lang, _DEFAULT_LOCALE)):
        if registry is not None:
            template = registry.messages(candidate).get(full_key)
            if isinstance(template, str) and template:
                formatted = _format_template(template, params)
                if formatted is not None:
                    return formatted
        section = _bundled_catalogue(candidate).get("notifications")
        if isinstance(section, dict):
            template = section.get(key)
            if isinstance(template, str):
                formatted = _format_template(template, params)
                if formatted is not None:
                    return formatted
    return key


def dedupe_key(event: str, sub: Subscription, detail: str) -> str:
    """Deterministic dedupe key for webhook retries and reconcile passes."""
    sub_ref = sub.provider_subscription_id or sub.tenant_id
    period_ts = (
        str(int(as_utc(sub.current_period_end).timestamp()))
        if sub.current_period_end is not None
        else "0"
    )
    raw = f"billing:{event}:{sub_ref}:{period_ts}:{detail}"
    if len(raw) <= DEDUPE_KEY_MAX:
        return raw
    digest = sha256(raw.encode()).hexdigest()[:32]
    return f"billing:{event}:{digest}"


def build_payment_failed_payload(
    app: FastAPI, sub: Subscription, *, locale: str
) -> NotificationPayload:
    if sub.status == c.SubscriptionStatus.UNPAID and sub.suspended_by_billing:
        body_key = "payment_failed_unpaid_suspended_body"
    elif sub.status == c.SubscriptionStatus.UNPAID:
        body_key = "payment_failed_unpaid_body"
    else:
        body_key = "payment_failed_past_due_body"
    return NotificationPayload(
        kind=c.NOTIF_KIND_PAYMENT_FAILED,
        title=localized_text(app, "payment_failed_title", locale=locale),
        body=localized_text(app, body_key, locale=locale),
        dedupe_key=dedupe_key("payment_failed", sub, sub.status),
    )


def build_ending_payload(
    app: FastAPI,
    sub: Subscription,
    *,
    canceled: bool,
    plan_name: str,
    locale: str,
) -> NotificationPayload:
    if canceled:
        return NotificationPayload(
            kind=c.NOTIF_KIND_SUBSCRIPTION_ENDING,
            title=localized_text(app, "subscription_ended_title", locale=locale),
            body=localized_text(app, "subscription_ended_body", locale=locale, plan=plan_name),
            dedupe_key=dedupe_key("subscription_ending", sub, "canceled"),
        )
    if sub.current_period_end is not None:
        end_date = as_utc(sub.current_period_end).strftime("%Y-%m-%d")
        body = localized_text(
            app,
            "subscription_scheduled_body_dated",
            locale=locale,
            plan=plan_name,
            date=end_date,
        )
    else:
        body = localized_text(
            app, "subscription_scheduled_body_undated", locale=locale, plan=plan_name
        )
    return NotificationPayload(
        kind=c.NOTIF_KIND_SUBSCRIPTION_ENDING,
        title=localized_text(app, "subscription_scheduled_title", locale=locale),
        body=body,
        dedupe_key=dedupe_key("subscription_ending", sub, "scheduled"),
    )
