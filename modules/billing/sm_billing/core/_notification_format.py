"""Localized message formatting and dedupe keys for billing notifications."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from importlib import resources
from typing import TYPE_CHECKING, Any, Final

from sm_billing.core import constants as c
from sm_billing.core import subjects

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
def _catalogue(locale: str) -> dict[str, Any]:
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
    """Resolve the active locale for billing notifications (falls back to ``en``)."""
    settings = getattr(getattr(app.state, "sm", None), "settings", None)
    app_loc = getattr(settings, "i18n_default_locale", None)
    if app_loc:
        return _normalize_locale(str(app_loc))
    env_loc = os.environ.get("SM_I18N_DEFAULT_LOCALE")
    return _normalize_locale(env_loc)


def localized_text(key: str, *, locale: str, **params: Any) -> str:
    """Format ``notifications.<key>`` from bundled billing locales with ``en`` fallback."""
    lang = _normalize_locale(locale)
    for candidate in (lang, _DEFAULT_LOCALE):
        section = _catalogue(candidate).get("notifications")
        if isinstance(section, dict):
            template = section.get(key)
            if isinstance(template, str):
                return template.format(**params) if params else template
    return key


def dedupe_key(event: str, sub: Subscription, detail: str) -> str:
    """Deterministic dedupe key for webhook retries and reconcile passes."""
    sub_ref = sub.provider_subscription_id or sub.tenant_id
    period_ts = (
        str(int(sub.current_period_end.timestamp())) if sub.current_period_end is not None else "0"
    )
    raw = f"billing:{event}:{sub_ref}:{period_ts}:{detail}"
    if len(raw) <= DEDUPE_KEY_MAX:
        return raw
    digest = sha256(raw.encode()).hexdigest()[:32]
    return f"billing:{event}:{digest}"


def build_payloads(
    sub: Subscription,
    *,
    transitions: Transitions,
    plan_name: str,
    locale: str,
) -> list[NotificationPayload]:
    payloads: list[NotificationPayload] = []

    if transitions.payment_failed:
        if sub.status == c.SubscriptionStatus.UNPAID and sub.suspended_by_billing:
            body_key = "payment_failed_unpaid_suspended_body"
        elif (
            sub.status == c.SubscriptionStatus.UNPAID
            and subjects.kind(sub.tenant_id) == c.SUBJECT_MODE_USER
        ):
            body_key = "payment_failed_unpaid_user_body"
        elif sub.status == c.SubscriptionStatus.UNPAID:
            body_key = "payment_failed_unpaid_body"
        else:
            body_key = "payment_failed_past_due_body"
        payloads.append(
            NotificationPayload(
                kind=c.NOTIF_KIND_PAYMENT_FAILED,
                title=localized_text("payment_failed_title", locale=locale),
                body=localized_text(body_key, locale=locale),
                dedupe_key=dedupe_key("payment_failed", sub, sub.status),
            )
        )

    if transitions.canceled:
        payloads.append(
            NotificationPayload(
                kind=c.NOTIF_KIND_SUBSCRIPTION_ENDING,
                title=localized_text("subscription_ended_title", locale=locale),
                body=localized_text("subscription_ended_body", locale=locale, plan=plan_name),
                dedupe_key=dedupe_key("subscription_ending", sub, "canceled"),
            )
        )
    elif transitions.scheduled_end:
        if sub.current_period_end is not None:
            end_date = sub.current_period_end.strftime("%Y-%m-%d")
            body = localized_text(
                "subscription_scheduled_body_dated", locale=locale, plan=plan_name, date=end_date
            )
        else:
            body = localized_text(
                "subscription_scheduled_body_undated", locale=locale, plan=plan_name
            )
        payloads.append(
            NotificationPayload(
                kind=c.NOTIF_KIND_SUBSCRIPTION_ENDING,
                title=localized_text("subscription_scheduled_title", locale=locale),
                body=body,
                dedupe_key=dedupe_key("subscription_ending", sub, "scheduled"),
            )
        )

    return payloads
