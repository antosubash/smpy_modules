"""Billing module constants.

Kept out of the call sites so no module name, route, permission or page
appears as a bare literal — see scripts/check_hardcoded_strings.py.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

PACKAGE: Final = "sm_billing"
MODULE_NAME: Final = "Billing"
# Prefix the console's strings are registered under: ``billing.<section>.<key>``.
LOCALE_NAMESPACE: Final = "billing"

ROUTE_PREFIX_API: Final = "/api/billing"
VIEW_PREFIX: Final = "/billing"
ADMIN_VIEW_PREFIX: Final = "/admin/billing"
WEBHOOK_PATH: Final = "/billing/webhooks/stripe"

# Modules this one depends on (value = that module's ModuleMeta.name).
_MODULE_TENANTS: Final = "Tenants"
_MODULE_SETTINGS: Final = "Settings"
_MODULE_REALTIME: Final = "realtime"
_MODULE_NOTIFICATIONS: Final = "Notifications"

# ── Realtime invalidation (optional ``simple_module_realtime`` extra) ──
REALTIME_CHANNEL: Final = "billing.subscription"
REALTIME_EVENT_UPDATED: Final = "updated"

# ── Notifications (optional ``simple_module_notifications`` extra) ───
NOTIF_STATE_ATTR: Final = "sm_notifications"
NOTIF_KIND_PAYMENT_FAILED: Final = "billing.payment_failed"
NOTIF_KIND_SUBSCRIPTION_ENDING: Final = "billing.subscription_ending"
NOTIF_LABEL_PAYMENT_FAILED: Final = "billing.notifications.payment_failed"
NOTIF_LABEL_SUBSCRIPTION_ENDING: Final = "billing.notifications.subscription_ending"

# ── Permissions ──────────────────────────────────────────────────────
PERM_VIEW: Final = "billing.view"
PERM_MANAGE: Final = "billing.manage"
PERM_PLATFORM_VIEW: Final = "billing.platform.view"
PERM_PLATFORM_MANAGE: Final = "billing.platform.manage"

# Tenant roles as the tenants resolver appends them to the principal
# (``tenants.core.constants.TENANT_ROLE_PREFIX`` + role) for the active tenant only.
ROLE_TENANT_OWNER: Final = "tenant:owner"
ROLE_TENANT_ADMIN: Final = "tenant:admin"
TENANT_ROLE_OWNER: Final = "owner"

# ── Inertia pages (pinned to files under pages/ by a test) ───────────
_PAGE_BILLING: Final = f"{MODULE_NAME}/Billing"
_PAGE_PLANS: Final = f"{MODULE_NAME}/Plans"
_PAGE_SUBSCRIPTIONS: Final = f"{MODULE_NAME}/Subscriptions"
_PAGE_CONNECTION: Final = f"{MODULE_NAME}/Connection"
_PAGE_USAGE: Final = f"{MODULE_NAME}/Usage"

# ── Menu ─────────────────────────────────────────────────────────────
MENU_LABEL: Final = "Billing"
MENU_LABEL_KEY: Final = "billing.menu.billing"
MENU_URL: Final = f"{VIEW_PREFIX}/"
MENU_ICON: Final = "credit-card"
MENU_KEY: Final = "billing.billing"
MENU_GROUP: Final = "organisation"
MENU_ORDER: Final = 100
ADMIN_MENU_LABEL: Final = "Billing"
ADMIN_MENU_URL: Final = f"{ADMIN_VIEW_PREFIX}/subscriptions"
ADMIN_MENU_KEY: Final = "billing.platform"
ADMIN_MENU_GROUP: Final = "access"

# ── Providers (stored values) ────────────────────────────────────────
PROVIDER_MANUAL: Final = "manual"
PROVIDER_STRIPE: Final = "stripe"
PROVIDERS: Final = (PROVIDER_MANUAL, PROVIDER_STRIPE)

# ── Entitlement keys this module knows about (suggestions in the editor)
ENTITLEMENT_SEATS: Final = "tenants.seats"
KNOWN_LIMIT_KEYS: Final = (ENTITLEMENT_SEATS,)

# The admin API's Subscriptions page size (``GET /admin/subscriptions``).
ADMIN_ROW_LIMIT: Final = 200
# The Subscriptions screen's page size.
ADMIN_PAGE_SIZE: Final = 50
# The longest Subscriptions search: the API rejects more, the screen truncates.
ADMIN_SEARCH_MAX: Final = 120

# Where the ``UsageMeter`` implementation lives (``sm_billing.contracts.metering``).
USAGE_STATE_ATTR: Final = "billing_usage"
# Where the ``MeterRegistry`` lives (``sm_billing.metering.registry``).
METERS_STATE_ATTR: Final = "billing_meters"

# ── Billing subject (who a plan and a counter belong to) ─────────────
USER_SUBJECT_PREFIX: Final = "user:"
SUBJECT_MODE_TENANT: Final = "tenant"
SUBJECT_MODE_USER: Final = "user"
# Where ``on_startup`` stores the mode (``sm_billing.core.subjects.subject_mode``).
SUBJECTS_STATE_ATTR: Final = "billing_subject_mode"

DEFAULT_PLAN_KEY: Final = "free"
DEFAULT_PLAN_NAME: Final = "Free"

SECRET_FIELDS: Final = frozenset({"stripe_secret_key", "stripe_webhook_secret"})


class PricingModel(StrEnum):
    FREE = "free"
    FLAT = "flat"
    PER_SEAT = "per_seat"


class Interval(StrEnum):
    MONTH = "month"
    YEAR = "year"


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    UNPAID = "unpaid"
    CANCELED = "canceled"
    INCOMPLETE = "incomplete"


#: Statuses whose plan is in force; everything else resolves to the default plan.
ENTITLED_STATUSES: Final = frozenset(
    {SubscriptionStatus.TRIALING, SubscriptionStatus.ACTIVE, SubscriptionStatus.PAST_DUE}
)

#: Provider statuses after which a subscription can never bill again.
PROVIDER_ENDED_STATUSES: Final = frozenset({"canceled", "incomplete_expired"})

#: Every other status Stripe has: what deleting a tenant must cancel
#: (``teardown``), including a first payment still pending (``incomplete``)
#: and a subscription that can be resumed (``paused``).
PROVIDER_CANCELABLE_STATUSES: Final = frozenset(
    {"trialing", "active", "past_due", "unpaid", "incomplete", "paused"}
)

#: What makes a new checkout answer ``already_subscribed`` — billing or
#: granting access, so a second one would double-charge. Deliberately not
#: ``incomplete``: after a failed first payment the owner must be able to start
#: checkout again (change-plan has no subscription to work on), and Stripe
#: expires the abandoned one on its own (``incomplete_expired``).
PROVIDER_CHECKOUT_BLOCKING_STATUSES: Final = frozenset({"trialing", "active", "past_due", "unpaid"})

#: Stripe statuses we fold onto ours (``incomplete_expired`` never paid).
STRIPE_STATUS_MAP: Final = {
    "trialing": SubscriptionStatus.TRIALING,
    "active": SubscriptionStatus.ACTIVE,
    "past_due": SubscriptionStatus.PAST_DUE,
    "unpaid": SubscriptionStatus.UNPAID,
    "canceled": SubscriptionStatus.CANCELED,
    "incomplete": SubscriptionStatus.INCOMPLETE,
    "incomplete_expired": SubscriptionStatus.CANCELED,
    "paused": SubscriptionStatus.UNPAID,
}

#: Its tenant comes from the re-fetched session's ``client_reference_id``.
CHECKOUT_COMPLETED: Final = "checkout.session.completed"

#: Webhook event types that trigger a subscription re-fetch.
HANDLED_EVENTS: Final = frozenset(
    {
        CHECKOUT_COMPLETED,
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
    }
)
