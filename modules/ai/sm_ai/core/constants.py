"""AI module constants.

Kept out of the call sites so no module name, route or permission appears as a
bare literal — see scripts/check_hardcoded_strings.py.
"""

from __future__ import annotations

from typing import Final, Literal

PACKAGE: Final = "sm_ai"
# Namespace the console strings in ``locales/en.json`` are registered under.
LOCALE_NAMESPACE: Final = "ai"
MODULE_NAME: Final = "Ai"

# Outside the web host (a Celery worker) settings are hydrated lazily and
# cached this long — framework 0.0.35 has no cross-process reload signal.
LAZY_SETTINGS_TTL_SECONDS: Final = 60.0
# How long an env/default fallback (database unreachable) is kept before retrying.
LAZY_SETTINGS_RETRY_SECONDS: Final = 5.0
# Upper bound on one worker-side settings read, connect included.
LAZY_SETTINGS_READ_TIMEOUT_SECONDS: Final = 5.0
# Where the host stores the secret it generated when SM_SECRET_KEY is unset
# (``simple_module_hosting.config._secret_key``; both names are private there, and
# tests/test_framework_pins.py fails when either moves, #125).
HOST_SETTINGS_PACKAGE: Final = "host"
HOST_SECRET_FIELD: Final = "secret_key"  # noqa: S105 - a settings field name, not a secret

ROUTE_PREFIX_API: Final = "/api/ai"
ROUTE_AGENTS: Final = "/agents"
ROUTE_THREADS: Final = "/threads"
ROUTE_THREAD_BY_ID: Final = "/threads/{thread_id}"
ROUTE_THREAD_MESSAGES: Final = "/threads/{thread_id}/messages"
ROUTE_THREAD_CANCEL: Final = "/threads/{thread_id}/cancel"
ROUTE_USAGE: Final = "/usage"
VIEW_PREFIX: Final = "/admin/ai"
LEGACY_VIEW_PREFIX: Final = "/ai"
LEGACY_VIEW_METHODS: Final = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
MENU_URL: Final = f"{VIEW_PREFIX}/"
MENU_LABEL: Final = "AI"
MENU_LABEL_KEY: Final = "ai.menu.ai"
MENU_GROUP: Final = "system"
MENU_KEY: Final = "ai.settings"
MENU_ICON: Final = "sparkles"
MENU_ORDER: Final = 520

# Modules this one depends on (value = that module's ModuleMeta.name).
_MODULE_SETTINGS: Final = "Settings"
_MODULE_NOTIFICATIONS: Final = "Notifications"

# Inertia page identifier, rendered via this constant at the view (the
# in-repo check_hardcoded_strings convention; the framework's SM003/SM004
# literal-pairing convention loses that tie-break — see endpoints/views.py).
# A unit test pins the value to pages/Settings.tsx.
_PAGE_SETTINGS: Final = f"{MODULE_NAME}/Settings"

PERM_MANAGE: Final = "ai.manage"
# Also needed to change ``allow_private_base_url`` (#347): the framework's
# settings permission, since that switch widens what the server may reach.
PERM_SETTINGS_EDIT: Final = "settings.edit"

# Provider identifiers (stored values — changing them breaks existing rows).
PROVIDER_ANTHROPIC: Final = "anthropic"
PROVIDER_OPENAI: Final = "openai"
PROVIDER_GOOGLE: Final = "google"
PROVIDER_OPENAI_COMPATIBLE: Final = "openai_compatible"

CHAT_PROVIDERS: Final = (
    PROVIDER_ANTHROPIC,
    PROVIDER_OPENAI,
    PROVIDER_GOOGLE,
    PROVIDER_OPENAI_COMPATIBLE,
)
# Anthropic offers no embeddings API.
EMBEDDING_PROVIDERS: Final = (
    PROVIDER_OPENAI,
    PROVIDER_GOOGLE,
    PROVIDER_OPENAI_COMPATIBLE,
)

# vLLM and friends ignore the key but the OpenAI protocol requires a non-empty
# value — same literal GeoWiki's AiClientFactory substitutes.
PLACEHOLDER_API_KEY: Final = "not-needed"

# Smallest valid embedding width; 0 means "not set". The API rejects anything
# lower, and AiSettings reads a lower stored value as 0 (#164).
MIN_EMBEDDING_DIM: Final = 0

# Providers with no default endpoint: their slot is unusable without a base URL.
PROVIDERS_NEEDING_BASE_URL: Final = frozenset({PROVIDER_OPENAI_COMPATIBLE})

ModelTier = Literal["chat", "fast", "vision"]

SLOT_CHAT: Final = "chat"
SLOT_FAST: Final = "fast"
SLOT_VISION: Final = "vision"
SLOT_EMBEDDING: Final = "embedding"
CHAT_TIERS: Final = (SLOT_CHAT, SLOT_FAST, SLOT_VISION)
OPTIONAL_CHAT_TIERS: Final = (SLOT_FAST, SLOT_VISION)
TEST_SLOTS: Final = (SLOT_CHAT, SLOT_FAST, SLOT_VISION, SLOT_EMBEDDING)
TEST_PROMPT: Final = "Reply with the single word: ok"
TEST_TIMEOUT_SECONDS: Final = 30

SECRET_FIELDS: Final = frozenset(
    {"chat_api_key", "fast_api_key", "vision_api_key", "embedding_api_key"}
)

# Agent guardrail defaults and lower bounds (API rejects lower; AiSettings
# tolerates lower stored values by falling back to the default).
DEFAULT_AGENT_MAX_REQUESTS: Final = 12
MIN_AGENT_MAX_REQUESTS: Final = 1
DEFAULT_AGENT_MAX_TOKENS: Final = 32_000
MIN_AGENT_MAX_TOKENS: Final = 1
DEFAULT_AGENT_REQUEST_TIMEOUT_SECONDS: Final = 120
MIN_AGENT_REQUEST_TIMEOUT_SECONDS: Final = 1
DEFAULT_THREAD_RETENTION_DAYS: Final = 90
MIN_THREAD_RETENTION_DAYS: Final = 0
DEFAULT_USAGE_RETENTION_DAYS: Final = 90
MIN_USAGE_RETENTION_DAYS: Final = 0
DEFAULT_MAX_ATTACHMENT_BYTES: Final = 4 * 1024 * 1024
MIN_MAX_ATTACHMENT_BYTES: Final = 1
DEFAULT_MAX_ATTACHMENTS_PER_TURN: Final = 4
MIN_MAX_ATTACHMENTS_PER_TURN: Final = 1

# Usage metering (#99): the billing counter every AI request charges, and the
# label its usage screens show, from this module's catalogue. The key is a
# ``Plan.limits`` key, so changing it orphans every plan's limit.
METER_REQUESTS: Final = "ai.requests"
METER_REQUESTS_LABEL_KEY: Final = "ai.meters.requests"
METER_KIND_COUNTER: Final = "counter"
METER_UNIT_COUNT: Final = "count"
# The optional billing module's contracts, whose RequiresQuota every metered
# route charges through (#336), and the registry billing puts on app.state.
BILLING_CONTRACTS: Final = "sm_billing.contracts"
BILLING_QUOTA_NAME: Final = "RequiresQuota"
BILLING_TOO_OLD: Final = (
    "simple_module_ai 0.0.16 needs simple_module_billing>=0.0.16 for request metering "
    "(sm_billing.contracts.RequiresQuota); upgrade billing (the `billing` extra) or uninstall it"
)
BILLING_METERS_ATTR: Final = "billing_meters"
BILLING_USAGE_ATTR: Final = "billing_usage"
BILLING_PACKAGE: Final = "sm_billing"
BILLING_USAGE_MODULE: Final = "sm_billing.contracts.metering"
"""Where billing's ``usage_meter`` lives: its entry for code with no app (workers)."""
IDEMPOTENCY_HEADER: Final = "Idempotency-Key"

# Notifications (#573): kinds registered at import time when
# simple_module_notifications is installed.
NOTIFICATION_KIND_JOB_FINISHED: Final = "ai.job_finished"
NOTIFICATION_KIND_JOB_FINISHED_LABEL_KEY: Final = "ai.notifications.job_finished"
NOTIFICATION_KIND_JOB_FINISHED_LABEL: Final = "AI job finished"
NOTIFICATION_KIND_JOB_FAILED: Final = "ai.job_failed"
NOTIFICATION_KIND_JOB_FAILED_LABEL_KEY: Final = "ai.notifications.job_failed"
NOTIFICATION_KIND_JOB_FAILED_LABEL: Final = "AI job failed"
DEFAULT_LONG_RUN_NOTIFY_SECONDS: Final = 30.0
