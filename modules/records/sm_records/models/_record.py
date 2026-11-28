"""Records — the document table — and their revision log, as a factory.

One call builds one table set (Phase 5 §6): the global set is
:func:`make_record_tables` with the ``records_`` prefix, and a declared
collection is the same call with ``records_c_<name>_``. Writing the columns
once is what makes "a collection's tables are identical in shape to the global
ones" a property of the code rather than of two definitions agreeing —
``tests/test_collections_ddl.py`` compares the emitted DDL to prove it.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any
from uuid import uuid4

from simple_module_db.models.mixins import AuditMixin, MultiTenantMixin, SoftDeleteMixin
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer
from sqlalchemy import Enum as SAEnum
from sqlmodel import Field

from sm_records.core.constants import (
    DEFAULT_CONTENT_LOCALE,
    MAX_DISPLAY_TITLE_LEN,
    MAX_LOCALE_LEN,
    MAX_SLUG_LEN,
    TRANSLATION_GROUP_LEN,
)
from sm_records.models._base import RECORD_SUFFIX, REVISION_SUFFIX, Base
from sm_records.models._factory import table_class
from sm_records.models._record_args import add_descending_indexes, record_args
from sm_records.models._record_tables import RecordTables


def new_uuid() -> str:
    """A record's public identifier, and — for a record with no siblings — its
    own translation group. Exported because :func:`create_record` needs both
    values to be *the same* string (Phase 5 §4.1), which it cannot arrange by
    letting two ``default_factory`` calls fire independently.

    It is a uuid4 hex, and that is what makes a uuid **unique across
    collections** in practice (Phase 5 §6.4) — per tenant, since the tenancy
    design §C: each record table carries its own ``(tenant_id, uuid)`` unique
    index, so nothing at the database level stops one uuid appearing in two
    collections, or in two tenants (an export from one imported into another
    keeps its uuids); nothing at the generator level makes it plausible within
    one tenant, and the importer generates uuids the same way. The README says so out loud, because
    the cross-collection reads below (referrers, ``?expand=``) resolve a target
    by uuid and would otherwise be relying on it silently.
    """
    return uuid4().hex


_new_uuid = new_uuid


class RecordStatus(str, enum.Enum):  # noqa: UP042
    DRAFT = "draft"
    PUBLISHED = "published"


class RevisionEvent(str, enum.Enum):  # noqa: UP042
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    RESTORE = "restore"


_RECORD_DOC = """One instance of a Record Type — YesSql's ``Document``.

``data`` is the payload and it is **never queried**: every filter and sort runs
against the index tables (``_index.py``) and joins back here by primary key.
The fixed columns on this row are the projection every record has regardless of
its type — the module's ``ContentItemIndex``.

``SoftDeleteMixin`` because content deletion should be recoverable, and the
framework's query filters already hide ``is_deleted`` rows — including on a
**collection's** table, because that filter is attached per mapper by
``issubclass(cls, SoftDeleteMixin)`` (``simple_module_db.models.listeners``) and a
generated class inherits the mixin like any other, with nothing to register.

``MultiTenantMixin`` for the same reason, and by the same mechanism (tenancy
design §B): the row is stamped from the bound tenant at flush and filtered by
it on read. Its ``tenant_id`` is also half of a composite foreign key to
``records_type (id, tenant_id)`` (``_record_args.record_args``), so a record's
tenant is always its type's — which is what makes every ``type_id``-scoped
index, unique constraint and index-table row per-tenant without a
``tenant_id`` of its own. Records bind ``default`` on a single-tenant host
(:mod:`sm_records.core.tenancy`), so the non-nullable column forces nothing on one."""

_REVISION_DOC = """Append-only snapshot of a record's payload, one per write.

Capped per record by ``revision_limit``; unbounded revisions on a busy type
outgrow the document table itself."""


def make_record_tables(prefix: str, *, class_suffix: str = "") -> RecordTables:
    """Build the document table and its revision log for one table set.

    ``class_suffix`` keeps the generated classes distinct in SQLAlchemy's
    declarative registry — see :mod:`sm_records.models._factory`.
    """
    record_table = f"{prefix}{RECORD_SUFFIX}"
    revision_table = f"{prefix}{REVISION_SUFFIX}"
    slug_index = f"ix_{record_table}_type_slug"
    group_locale_index = f"ix_{record_table}_group_locale"
    uuid_index = f"uq_{record_table}_tenant_uuid"

    class _Record(AuditMixin, SoftDeleteMixin, MultiTenantMixin):
        id: int | None = Field(default=None, primary_key=True)
        uuid: str = Field(default_factory=_new_uuid, max_length=32)
        """The identifier used in relations and the public API, so an export /
        import round trip never depends on autoincrement. Unique per tenant,
        by the ``uq_<table>_tenant_uuid`` index in ``record_args``."""

        type_id: int = Field(sa_column=Column(Integer, nullable=False, index=True))
        """``records_type`` whichever set this is: the type tables stay global
        (§6.4), and the type row is what *names* the collection. The foreign
        key is the composite ``(type_id, tenant_id)`` one in ``record_args`` —
        a column-level ``ForeignKey`` cannot span two columns."""

        data: dict[str, Any] = Field(
            default_factory=dict,
            sa_column=Column(JSON, nullable=False, default=dict),
        )
        """The payload. History, not the query surface — design §7.2, §8.3."""

        schema_version: int = Field(sa_column_kwargs={"nullable": False})
        """Which ``RecordType.schema_version`` this row was last written against."""

        version: int = Field(default=1, sa_column_kwargs={"nullable": False})
        """Optimistic concurrency. Every write sends the version it read; a
        mismatch is a 409. Design doc §5.1."""

        status: RecordStatus = Field(
            default=RecordStatus.DRAFT,
            sa_column=Column(
                SAEnum(RecordStatus, name=f"{prefix}record_status"),
                nullable=False,
                index=True,
            ),
        )
        """The enum's *type name* is prefixed too. Postgres creates a named type
        per ``sa.Enum``, and two table sets sharing one name would make the
        second ``CREATE TYPE`` a duplicate — the same reason the indexes above
        are named after their table."""

        slug: str | None = Field(default=None, max_length=MAX_SLUG_LEN)
        locale: str = Field(default=DEFAULT_CONTENT_LOCALE, max_length=MAX_LOCALE_LEN)
        """The language this record is written in, **fixed for its lifetime**.

        Every record has one, including on a monolingual install: a nullable
        column would mean every slug lookup had to spell "this locale or
        nothing", and the row that predates the feature would be the one that
        behaves differently. There is no ``locale`` on ``RecordUpdate`` — moving
        a record between languages would strand its slug in the old one, so the
        only way to have the same content in two languages is
        ``POST /records/{uuid}/translations``, which creates a sibling (§4.3).

        The default is the literal ``"en"`` and not the configured
        ``default_content_locale``: this is a column default the ORM applies
        with no request and no ``app.state`` in reach, and the write path
        (``services.records.create_record``) resolves the configured value.
        """

        translation_group: str = Field(
            default_factory=new_uuid, max_length=TRANSLATION_GROUP_LEN, index=True
        )
        """What a record and its translations share.

        A generated key rather than a pointer at "the original", because there
        is no original: translations are siblings, and pointing each at a source
        would make deleting the English record orphan the German one — or
        quietly re-parent it. ``create_record`` sets it to the record's **own
        uuid**, so a record with no siblings is alone in a group named after
        itself; a record created through ``POST /translations`` joins the
        source's group instead. Deleting a record never touches its siblings: a
        group is a grouping, not a cascade.
        """
        display_title: str = Field(default="", max_length=MAX_DISPLAY_TITLE_LEN)
        """Denormalised from ``RecordType.display_field`` on write, recomputed
        by the reindex, so the list screen never parses JSON to render a row."""
        position: int = Field(default=0, sa_column_kwargs={"nullable": False})
        published_at: datetime | None = Field(
            default=None,
            sa_column=Column(DateTime(timezone=True), nullable=True, index=True),
        )

        invalid_since: datetime | None = Field(
            default=None,
            sa_column=Column(DateTime(timezone=True), nullable=True, index=True),
        )
        """When this record stopped satisfying its type's schema, or ``NULL``.

        The **stored** half of §8.3's "marked, not hidden". The badge itself
        has always been *derived* (``services._payload.read_view`` validates
        the payload on read), which is right for one record and unusable for a
        list: a page of fifty would pay fifty validator passes to draw fifty
        badges, so the list turns the check off — and nothing could then show,
        count or filter what a forced change had left behind.

        Written and cleared by :mod:`sm_records.records.services.schema_changes._invalid`, which
        documents when. A *timestamp* rather than a flag because "since when"
        is the only extra fact the marking knows; the filter grammar reads it
        as the boolean ``invalid`` (:mod:`sm_records.records.index._fixed`), and the
        public read shape does not carry it at all.
        """

    class _Revision(MultiTenantMixin):
        id: int | None = Field(default=None, primary_key=True)
        record_id: int = Field(
            sa_column=Column(ForeignKey(f"{record_table}.id", ondelete="CASCADE"), nullable=False)
        )
        """This set's own record table — a revision never crosses a collection."""
        schema_version: int = Field(sa_column_kwargs={"nullable": False})
        version: int = Field(sa_column_kwargs={"nullable": False})
        """The ``Record.version`` this snapshot *produced*."""
        data: dict[str, Any] = Field(
            default_factory=dict,
            sa_column=Column(JSON, nullable=False, default=dict),
        )
        display_title: str = Field(default="", max_length=MAX_DISPLAY_TITLE_LEN)
        event: RevisionEvent = Field(
            sa_column=Column(SAEnum(RevisionEvent, name=f"{prefix}revision_event"), nullable=False)
        )
        created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
        created_by: str | None = Field(default=None, max_length=255)

    document = table_class(
        f"Record{class_suffix}",
        (Base, _Record),
        tablename=record_table,
        table_args=record_args(record_table, slug_index, group_locale_index, uuid_index),
        doc=_RECORD_DOC,
    )
    # After the class, not inside ``record_args``: these three indexes are
    # declared over the real ``Column`` objects, which ``__table_args__`` does
    # not have (it is evaluated while the table is being built and can only
    # name columns as strings). ``_record_args._DescNullsLast`` says what
    # Alembic does with an index whose columns it cannot find.
    add_descending_indexes(document.__table__)

    return RecordTables(
        record=document,
        revision=table_class(
            f"RecordRevision{class_suffix}",
            (Base, _Revision),
            tablename=revision_table,
            table_args=(Index(f"ix_{revision_table}_record_id", "record_id", "id"),),
            doc=_REVISION_DOC,
        ),
        slug_index=slug_index,
        group_locale_index=group_locale_index,
        uuid_signatures=(uuid_index, f"{record_table}.tenant_id, {record_table}.uuid"),
        slug_signatures=(
            slug_index,
            f"{record_table}.type_id, {record_table}.locale, {record_table}.slug",
        ),
        group_locale_signatures=(
            group_locale_index,
            f"{record_table}.type_id, {record_table}.translation_group, {record_table}.locale",
        ),
    )
