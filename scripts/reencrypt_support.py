"""What ``reencrypt_secrets.py`` rewrites, and how it decides (#351).

Kept apart from the command so the decisions can be tested without a database:
which settings rows hold an encrypted secret, which copy of the stored-secret
crypto owns each, and what each row needs. A secret is either a settings row
(``TARGETS``) or a column of a module's own table (``COLUMN_TARGETS``: events'
subscription addresses, which exist per row and per tenant).

The targets are listed here rather than read from the installed modules, so a
row left behind by a module that is no longer installed is still found (and
reported, since nothing can decrypt it). ``scripts/tests`` checks ai's,
billing's and records' lists against their modules' own constants; newsletter
has no such constant (its one field is ``smtp_password``).
"""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass
from types import ModuleType
from typing import Final

TARGETS: Final[dict[str, tuple[str, ...]]] = {
    "sm_ai": ("chat_api_key", "fast_api_key", "vision_api_key", "embedding_api_key"),
    "sm_billing": ("stripe_secret_key", "stripe_webhook_secret"),
    "sm_newsletter": ("smtp_password",),
    "sm_notifications": ("vapid_private_key",),
    "sm_records": ("public_submissions_captcha_secret",),
}
"""``package → fields`` stored as ``enc:``. Every scope is scanned, because the
settings table allows one; in practice they are SYSTEM rows."""

COLUMN_TARGETS: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "sm_events": (("events_subscription", "url_enc"),),
    "sm_newsletter": (("newsletter_keila_config", "api_key_enc"),),
    "sm_webhooks": (
        ("webhooks_endpoint", "signing_secret"),
        ("webhooks_endpoint", "previous_signing_secret"),
    ),
}
"""``package → (table, column)`` pairs that hold an ``enc:`` value, one per row and tenant.
A deleted subscription's column is empty, which is nothing to rewrite."""

# Outcomes. The first two need nothing; the next three are rewritten; the last
# two stop the whole run.
EMPTY: Final = "empty"
CURRENT: Final = "current"
ROTATE: Final = "rotate"
UPGRADE: Final = "upgrade"
SEAL: Final = "seal"
PLAINTEXT_KEPT: Final = "plaintext (kept)"
UNREADABLE: Final = "unreadable"
NOT_INSTALLED: Final = "module not installed"

REWRITES: Final = frozenset({ROTATE, UPGRADE, SEAL})
ERRORS: Final = frozenset({UNREADABLE, NOT_INSTALLED})


@dataclass(frozen=True)
class Row:
    scope: str
    scope_id: str
    key: str
    value: str
    value_type: str

    @property
    def package(self) -> str:
        return self.key.partition(".")[0]

    @property
    def field(self) -> str:
        return self.key.partition(".")[2]

    def where(self) -> str:
        """How the row is named in output — never with its value."""
        scope = self.scope if not self.scope_id else f"{self.scope}:{self.scope_id}"
        return f"{self.key} ({scope})"


@dataclass(frozen=True)
class ColumnRow:
    """One sealed value in a module's own table (never printed: only where it is)."""

    package: str
    table: str
    column: str
    tenant_id: str
    row_id: object
    """As the database returns it (a UUID on Postgres, text on SQLite): compared back as it is."""
    value: str

    def where(self) -> str:
        """How the row is named in output: the table, the tenant and the id, never the value."""
        return f"{self.table}.{self.column} (tenant {self.tenant_id}, id {self.row_id})"


@dataclass(frozen=True)
class Plan:
    row: Row | ColumnRow
    outcome: str
    new_value: str | None = None  # the encoded column value to write


def packages() -> list[str]:
    """Every package that owns a secret, settings row or column."""
    return list(dict.fromkeys([*TARGETS, *COLUMN_TARGETS]))


def target_keys() -> list[str]:
    return [f"{package}.{field}" for package, fields in TARGETS.items() for field in fields]


def crypto_for(package: str) -> ModuleType | None:
    """The package's own crypto copy, imported directly — so a module that is
    installed but not enabled is still handled — or ``None`` if not installed."""
    try:
        return importlib.import_module(f"{package}.core.crypto")
    except ModuleNotFoundError as exc:
        if (exc.name or "").partition(".")[0] != package:
            raise  # an installed module with a missing dependency is not "not installed"
        return None


def install_secret(secret: str) -> None:
    """Make every installed copy encrypt under ``secret`` (the app's key)."""
    for package in packages():
        crypto = crypto_for(package)
        if crypto is not None:
            crypto.sealed.set_provider(lambda: secret)


def _installed_copies():
    """Every installed package's crypto copy."""
    for package in packages():
        crypto = crypto_for(package)
        if crypto is not None:
            yield crypto


def check_secret() -> None:
    """Fail once, before any row is planned, when a copy has no current secret.

    Raises that copy's ``RuntimeError`` (it names the setting, not a value),
    rather than letting the first row's plan raise it.
    """
    for crypto in _installed_copies():
        crypto.sealed.current_secret()


def check_previous() -> None:
    """Parse ``SM_SECRET_KEY_PREVIOUS`` as every installed copy will.

    The copies read it only for a value the current key cannot open, so a run
    whose rows are all current would never notice a malformed variable; the
    script checks it first, before anything is decided or written. Raises the
    copy's ``RuntimeError``, which names the variable and never its value.
    """
    for crypto in _installed_copies():
        crypto.previous_secrets()


def _decode(row: Row) -> str | None:
    """The stored string (``""`` for a json ``null``), or ``None`` for a json row
    that holds something else."""
    if row.value_type != "json":
        return row.value
    try:
        value = json.loads(row.value)
    except ValueError:
        return None
    if value is None:  # a nullable field emptied: nothing to rotate, not an error
        return ""
    return value if isinstance(value, str) else None


def _encode(row: Row, value: str) -> str:
    return json.dumps(value) if row.value_type == "json" else value


def _outcome(
    crypto: ModuleType, stored: str, field: str, *, seal_plaintext: bool
) -> tuple[str, str | None]:
    """``(outcome, new stored string)`` for one non-empty stored value."""
    if not crypto.is_encrypted(stored) and not seal_plaintext:
        return PLAINTEXT_KEPT, None
    try:
        new = crypto.reencrypt_value(stored, field)
    except RuntimeError:
        raise  # no secret, or an unreadable SM_SECRET_KEY_PREVIOUS: stop the run
    except Exception:  # each copy raises its own unreadable error
        return UNREADABLE, None
    if new is None:
        return CURRENT, None
    if stored.startswith(crypto.ENC_V2):
        return ROTATE, new
    if stored.startswith(crypto.ENC_V1):
        return UPGRADE, new
    return SEAL, new


def plan_row(row: Row, *, seal_plaintext: bool = True) -> Plan:
    """What ``row`` needs. Never raises for a bad value; the plan says so."""
    crypto = crypto_for(row.package)
    if crypto is None:  # first: an orphaned row is reported as such, whatever it holds
        return Plan(row, NOT_INSTALLED)
    stored = _decode(row)
    if stored is None:
        return Plan(row, UNREADABLE)
    if not stored:
        return Plan(row, EMPTY)
    outcome, new = _outcome(crypto, stored, row.field, seal_plaintext=seal_plaintext)
    return Plan(row, outcome, None if new is None else _encode(row, new))


def plan_column_row(row: ColumnRow, *, seal_plaintext: bool = True) -> Plan:
    """What one sealed column value needs. An empty one (a deleted row) needs nothing."""
    crypto = crypto_for(row.package)
    if crypto is None:
        return Plan(row, NOT_INSTALLED)
    if not row.value:
        return Plan(row, EMPTY)
    outcome, new = _outcome(crypto, row.value, row.column, seal_plaintext=seal_plaintext)
    return Plan(row, outcome, new)


def looks_encrypted(value: str) -> bool:
    """A stored value carrying an ``enc:`` prefix, plain or as a JSON string."""
    return value.startswith(("enc:", '"enc:'))
