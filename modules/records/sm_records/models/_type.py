"""Record Types — the runtime-defined schemas — and their revision log."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from simple_module_db.models.mixins import AuditMixin, MultiTenantMixin
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, UniqueConstraint, false
from sqlmodel import Field

from sm_records.core.constants import MAX_COLLECTION_COLUMN_LEN, MAX_KEY_LEN, MAX_LABEL_LEN
from sm_records.models._base import TYPE_REVISION_TABLE, TYPE_TABLE, Base

TYPE_KEY_INDEX = "uq_records_type_tenant_key"
TYPE_ID_TENANT_UNIQUE = "uq_records_type_id_tenant_id"


class RecordType(Base, AuditMixin, MultiTenantMixin, table=True):  # ty: ignore[unsupported-base]
    """A user-defined content type.

    ``fields`` is the whole schema, as JSON. Changing it is an ``UPDATE`` of
    this one row — no DDL anywhere. What happens to the records already stored
    against the old shape is the design doc's §8, and it hinges on two columns
    here: ``schema_version``, stamped onto every record write so a row knows
    which shape it was written in, and ``reindex_pending``, the operational
    marker for fields whose index rows are mid-rebuild.

    **Tenant-owned** (``MultiTenantMixin``, tenancy design §B): the type is the
    tenant root. Its key is unique *per tenant* — two tenants may both have a
    ``post`` — and ``(id, tenant_id)`` is unique so every table set's document
    table can reference it with a composite foreign key, which is what makes a
    record's tenant always its type's.
    """

    __tablename__ = TYPE_TABLE
    __table_args__ = (
        Index(TYPE_KEY_INDEX, "tenant_id", "key", unique=True),
        UniqueConstraint("id", "tenant_id", name=TYPE_ID_TENANT_UNIQUE),
    )

    id: int | None = Field(default=None, primary_key=True)

    key: str = Field(max_length=MAX_KEY_LEN)
    """Stable identifier used in URLs, the API and relation targets.
    Immutable after creation — a rename would strand all three. Unique within
    its tenant (:data:`TYPE_KEY_INDEX`), not across the install."""

    label: str = Field(max_length=MAX_LABEL_LEN)
    label_plural: str = Field(max_length=MAX_LABEL_LEN)
    description: str | None = Field(default=None, max_length=1000)
    icon: str | None = Field(default=None, max_length=64)
    """A lucide icon name, for the type list."""

    fields: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    """Ordered field definitions. Validated shape: ``sm_records.schema.fields``."""

    schema_version: int = Field(default=1, sa_column_kwargs={"nullable": False})
    """Bumped on every change to ``fields``. Every record stamps the version it
    was last written against; the validator cache is keyed on it."""

    display_field: str | None = Field(default=None, max_length=MAX_KEY_LEN)
    """Which field's value becomes ``Record.display_title``."""
    slug_field: str | None = Field(default=None, max_length=MAX_KEY_LEN)

    collection: str | None = Field(default=None, max_length=MAX_COLLECTION_COLUMN_LEN)
    """Which **table set** this type's documents live in — Phase 5 §6.2.

    ``None`` is the global tables, which is what every type written before this
    column existed carries and what every type carries on a host that declares
    no collection. A non-null value names a collection the host declared in
    code (:func:`sm_records.collections.declare_collection`); every read and
    write resolves it through ``models.tables_for(rtype)``.

    **Set on create, changed only by a move.** ``PUT /types/{key}`` with a
    different value copies the type's records, revisions and index rows into
    the target set in one transaction (:mod:`sm_records.records.services.type_writes._type_move`).
    References need no re-pointing: they name a target by uuid and type.

    Nullable with no backfill on purpose: that is what makes the migration
    additive and the feature inert on a host that never uses it (§6.5).
    """

    is_public: bool = Field(default=False)
    """Gates the anonymous read API. Off by default."""

    public_submissions: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSON, nullable=True)
    )
    """Whether, and how, this type accepts submissions from the website (#101):
    the stored form of ``web.schemas.public_submissions.PublicSubmissionsConfig``,
    or ``None`` for an ordinary type. Its ``kind`` is set once and decides the
    ``sm_*`` system fields injected into ``fields``
    (``sm_records.public_submissions.spec``).

    Operational like ``is_public``: not snapshotted in ``records_type_revision``
    and bumps no ``schema_version`` — except the first ``kind``, which adds the
    system fields as an ordinary additive schema change. Nullable with no
    backfill: null means "not a submissions type", so the migration is additive
    and the feature inert until a type opts in."""

    show_in_menu: bool = Field(
        default=False,
        sa_column_kwargs={"server_default": false()},
    )
    """Whether this type gets its own entry in the admin sidebar.

    Off by default: the module's "Records" hub entry is what every type is
    reachable through, and a sidebar that grew an item per type would be
    unusable on an install with thirty of them. Turning it on adds one item
    labelled :attr:`label_plural`, pointing at this type's record list, next
    to the hub — see :mod:`sm_records.menu`.

    Not a schema field: it changes no record, bumps no ``schema_version`` and
    writes no revision, which is why ``services.type_writes._type_update`` treats it like
    ``is_public`` rather than like anything in ``fields``.

    ``server_default`` is declared here as well as in revision
    ``b81c5f3a27d6``, which needed it to add the column to a populated table.
    Alembic's ``compare_server_default`` is off in ``host/migrations/env.py``,
    so the two disagreeing was invisible to ``alembic check`` — a comparison
    run with it on reports ``modify_default`` for this one column, and a
    ``create_all``-built database (every test suite) had no default where a
    migrated one does. Declaring it is what the rest of the schema does:
    ``users_user.is_external`` carries the same ``sa_column_kwargs``.
    """

    translatable: bool = Field(default=False)
    """Whether this type's records may be authored in more than one content
    locale (Phase 5 §4.1).

    Off by default, which is what keeps content i18n inert on a host that never
    asks for it: a type that is not translatable has every record in the
    default content locale, shows no language UI, and refuses a create naming
    any other locale.

    Flipping it **on** is additive — existing records already carry the default
    locale. Flipping it **off** while records in another locale exist is
    refused with a 409 (``services.type_writes._type_update``), because those records would
    otherwise become unreachable through a UI that no longer offers their
    language."""

    allowed_roles: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    """Roles permitted to write, on top of the static permission. Empty means
    any role holding the permission. Invisible in the framework's role editor —
    design doc §10."""

    version: int = Field(default=1, sa_column_kwargs={"nullable": False})
    """Optimistic concurrency on the schema itself. Design doc §8.6."""

    reindex_pending: dict[str, str] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    """Field keys whose index rows are being rebuilt, each mapped to the
    ISO-8601 UTC instant the rebuild was enqueued at.

    A mapping rather than the list design §8.5 first described, because §8.9's
    health check has to answer "has this been pending *too long*" — an orphaned
    reindex, whose background task died with the worker that owned it, is
    recoverable but silent, and a bare list of keys cannot say when it started.
    The column is plain ``JSON``, so this costs no migration.

    The reserved key ``"*"`` means "rebuild the whole type", which is what a
    ``display_field`` change enqueues: every record's ``display_title`` is
    denormalised from it (§18 Q2). No field can collide with it —
    ``TYPE_KEY_PATTERN`` requires a lowercase letter first — so a ``"*"``
    marker never refuses a filter.

    Operational state kept *outside* ``fields`` so a revision snapshot never
    captures it: a rollback could otherwise resurrect an ``indexing`` marker.
    """


class RecordTypeRevision(Base, MultiTenantMixin, table=True):  # ty: ignore[unsupported-base]
    """Append-only snapshot of a type's schema, one row per change.

    Tiny by construction — types are few and schema edits are rare — and never
    capped: it is what makes a bad schema edit reversible, and a bad schema
    edit damages every row of the type at once. Tenant-owned like its type:
    the ORM adds it and reads it as a top-level entity (tenancy design §B).
    """

    __tablename__ = TYPE_REVISION_TABLE
    __table_args__ = (Index("ix_records_type_revision_type_version", "type_id", "version"),)

    id: int | None = Field(default=None, primary_key=True)
    type_id: int = Field(
        sa_column=Column(ForeignKey(f"{TYPE_TABLE}.id", ondelete="CASCADE"), nullable=False)
    )
    version: int = Field(sa_column_kwargs={"nullable": False})
    """The ``RecordType.version`` this snapshot *produced*."""
    schema_version: int = Field(sa_column_kwargs={"nullable": False})
    fields: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    display_field: str | None = Field(default=None, max_length=MAX_KEY_LEN)
    slug_field: str | None = Field(default=None, max_length=MAX_KEY_LEN)
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    created_by: str | None = Field(default=None, max_length=255)
