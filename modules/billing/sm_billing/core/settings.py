"""Billing settings — DB-backed via ``register_module_settings``.

No environment, ``.env`` or secrets-file sources (``DbBackedSettings``): an
``SM_BILLING_*`` variable is dead. Configure on the Settings screen, on
``/admin/billing/connection``, or with ``scripts/set_setting.py``. Both Stripe
secrets seal on serialization; headless writes take JSON strings.

``provider`` and ``reconcile_interval_minutes`` are first read in
``on_startup``, which builds the provider object and the reconcile loop; a save
that changes either (or a Stripe secret) rebuilds them through
``sm_billing.core.live``, so neither needs a restart. The ``usage_*`` fields are read
per use (the sweep interval on every tick), so they need none either.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from pydantic import Field
from simple_module_core.settings.settings_base import DbBackedSettings

from sm_billing.core import constants as c
from sm_billing.core.sealed_secret import SealedSecret

_GROUP = {"group": "Billing"}
_RESTART: Final[dict[str, Any]] = {**_GROUP, "requires_restart": True}
_PROVIDER = {**_GROUP, "choices": list(c.PROVIDERS)}


class BillingSettings(DbBackedSettings):
    """Configuration for the billing module."""

    provider: str = Field(
        default=c.PROVIDER_MANUAL,
        description=(
            "Payment provider. 'manual': admins assign plans by hand, no payment. "
            "'stripe': Checkout, Customer Portal and webhooks (needs both Stripe secrets)."
        ),
        json_schema_extra=_PROVIDER,
    )
    stripe_secret_key: SealedSecret = Field(
        default="",
        description="Stripe secret API key (sk_live_… / sk_test_…). Stored encrypted.",
    )
    stripe_webhook_secret: SealedSecret = Field(
        default="",
        description="Signing secret of the Stripe webhook endpoint (whsec_…). Stored encrypted.",
    )
    return_base_url: str = Field(
        default="",
        description=(
            "Origin Stripe returns visitors to after Checkout and the portal, e.g. "
            "https://app.example.com. Empty: the host's public_base_url on a "
            "single-tenant host; with neither, production refuses Checkout and the "
            "portal, and only development, testing or a multi-tenant host use the "
            "request's own origin."
        ),
    )
    reconcile_interval_minutes: int = Field(
        default=0,
        ge=0,
        description=(
            "Re-read every Stripe subscription not synced within this many minutes, "
            "on a loop inside the app — the safety net for missed webhooks and failed "
            "seat pushes. 0 turns the loop off (run “smpy billing reconcile” from cron "
            "instead). 60 is a sensible value."
        ),
        json_schema_extra=_GROUP,
    )
    usage_hold_ttl_seconds: int = Field(
        default=900,
        ge=30,
        le=30 * 24 * 3600,
        description=(
            "How long a usage hold (a reserved slot of a gauge meter, such as a running "
            "job) lasts unless its meter or the caller sets a TTL. A holder that crashes "
            "gives the slot back when it lapses."
        ),
        json_schema_extra=_GROUP,
    )
    usage_sweep_interval_seconds: int = Field(
        default=60,
        ge=0,
        description=(
            "Seconds between sweeps that expire lapsed usage holds and purge the old "
            "ledger. 0 turns the sweep off (only for a host that runs it elsewhere)."
        ),
        json_schema_extra=_GROUP,
    )
    usage_event_retention_days: int = Field(
        default=400,
        ge=0,
        description=(
            "Days the usage ledger is kept; the per-period totals are kept forever. "
            "0 keeps the ledger forever."
        ),
        json_schema_extra=_GROUP,
    )
    subject_mode: Literal["tenant", "user"] = Field(
        default="tenant",
        description=(
            "Who holds a subscription and a usage counter. 'tenant': each organisation "
            "(or the single default tenant). 'user': each signed-in user, for a "
            "single-tenant host where people subscribe as themselves; refuses to start "
            "with multi_tenant on."
        ),
        json_schema_extra=_RESTART,
    )
