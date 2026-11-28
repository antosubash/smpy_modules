"""Emptying a type's trash, set-based — and the identity a purge leaves behind.

Split out of :mod:`sm_records.records.services.bulk` for the file cap, along the seam
that module's docstring already draws: everything there is a pass over records
one at a time through the single-record service, and everything here is one
statement per table over a set of them. ``bulk`` re-exports both names, so
callers still import one module.

The shape is :func:`~sm_records.records.services.delete._lifecycle.purge_type_records`'s,
narrowed from "every record of the type" to "every trashed record matching
this filter", and it keeps that function's two rules: read the identity
columns *before* deleting, because a ``RecordPurged`` is the one event nobody
can reconstruct afterwards, and mark the session written by hand, because core
DML does not fire ``after_flush``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core import events
from sm_records.core.tenancy import bound_tenant
from sm_records.models import RecordType, tables_for
from sm_records.public_submissions.registration import seats
from sm_records.records.index.query import Filter, filtered, only_trashed
from sm_records.records.services._common import mark_written
from sm_records.records.services._lock import lock_type
from sm_records.records.services.delete._forget_deliveries import forget_deliveries
from sm_records.records.services.errors import Conflict

__all__ = ["Identity", "empty_trash"]

_CHUNK = 500
"""How many ids one ``IN`` clause of the purge carries. A trash holding a
hundred thousand rows is one bind parameter per row otherwise, which asyncpg
refuses outright past 32,767 — and a statement that size is not one any
planner handles gracefully either."""


@dataclass(slots=True)
class Identity:
    """The three columns a ``RecordPurged`` carries, kept after the row is gone.

    The shape ``services._common.PurgedRecord`` names for the type delete,
    spelled as a dataclass because these are read as a column select and
    handed straight to the event builder.
    """

    uuid: str
    locale: str
    translation_group: str


async def _purge_ids(db: AsyncSession, rtype: RecordType, ids: list[int]) -> None:
    """Really delete these rows, and their index and revision rows.

    By core statement: ``session.delete()`` cannot do this, because the
    framework's ``before_flush`` listener intercepts the delete of any
    ``SoftDeleteMixin`` row, expunges it and re-adds it with
    ``is_deleted = True`` (``simple_module_db.models.listeners``). That is the right
    default and it makes a hard delete unexpressible through the ORM — so the
    session is marked written by hand, because core DML does not fire
    ``after_flush``, and a caller holding an instance expunges it itself.
    ``_lifecycle.hard_delete_record`` is this for one id.

    Revisions are deleted explicitly although the FK says ``ON DELETE
    CASCADE``: SQLite does not enforce foreign keys unless
    ``PRAGMA foreign_keys`` is on, and it is not here, so relying on the
    cascade would leave orphaned revision rows on the default dev backend and
    not on Postgres.

    By id and in chunks rather than by the filter that selected them: the
    filter compiles to a semi-join over the index tables, and this deletes
    those first, so a second evaluation would match nothing. Index rows go
    first for the same reason ``purge_type_records`` deletes revisions before
    documents — every statement here reads what a later one removes.

    **No reduce delta.** A trashed record was decremented out of every
    maintained aggregate when it was trashed (``_lifecycle._trash``), and only
    trashed records reach here, so a second decrement would take the group
    below the truth.
    """
    tables = tables_for(rtype)
    revision, document = tables.revision, tables.record
    # The documents and revisions say their tenant: Core DML is filtered by
    # nothing else (tenancy design §E). The index tables carry none — they
    # are keyed by ``record_id``, whose record is its type's tenant's.
    tenant = bound_tenant()
    for start in range(0, len(ids), _CHUNK):
        batch = ids[start : start + _CHUNK]
        if seats.is_registration(rtype):  # free what these records still hold, before they go
            held = select(document.uuid).where(
                document.id.in_(batch), document.tenant_id == tenant
            )  # trashed rows: the soft-delete filter would hide exactly the ones being purged
            held = held.execution_options(include_deleted=True)
            await seats.on_purged(db, rtype, list((await db.execute(held)).scalars()))
        for table in tables.index_tables:
            await db.execute(sa_delete(table).where(table.record_id.in_(batch)))
        await db.execute(
            sa_delete(revision).where(revision.record_id.in_(batch), revision.tenant_id == tenant)
        )
        uuids = select(document.uuid).where(document.id.in_(batch), document.tenant_id == tenant)
        await forget_deliveries(db, tenant, uuids, lock=document.id.in_(batch), table=document)
        gone = await db.execute(
            sa_delete(document).where(document.id.in_(batch), document.tenant_id == tenant)
        )
        # Every caller holds the type lock and selected these ids under it, so
        # a shortfall is a writer that skipped the protocol — refused, and the
        # request's rollback restores the rows this pass already deleted,
        # rather than a ``RecordPurged`` published for a row nobody purged.
        if gone.rowcount != len(batch):
            raise Conflict(
                f"{len(batch) - gone.rowcount} record(s) of {rtype.key!r} changed while "
                "they were being purged; nothing was purged — send the request again"
            )
    await db.flush()
    mark_written(db)


async def empty_trash(
    db: AsyncSession,
    rtype: RecordType,
    *,
    filters: Sequence[Filter] = (),
) -> list[Identity]:
    """Purge every trashed record of ``rtype``, or the filtered part of it.

    Returns the identity of each record purged, and emits one ``RecordPurged``
    per entry, which is the contract every other purge keeps
    and the only way a subscriber hears about a record that is no longer there
    to be read.

    ``filters`` is the listing grammar's, unchanged and refused the same way
    (``QueryError`` propagates; the endpoint layer owns the 400/409 split), so
    "empty the part of the trash this screen is showing" is the query the
    screen listed it with. Index rows survive a soft delete (§7.3), which is
    what makes the trash filterable at all.
    """
    # The lock before the select, so the ids are the ones the purge deletes and
    # the tables are the ones the type is in (``services._lock.lock_types``).
    await lock_type(db, rtype)
    cls = tables_for(rtype).record
    # Four columns and no entity: the identities the events need and the ids
    # the delete needs, in one statement rather than ten thousand ORM
    # instantiations. Naming the mapper's columns is what keeps the
    # soft-delete filter attached, which ``only_trashed`` then lifts and
    # replaces with "the trash and only the trash".
    columns = select(cls.id, cls.uuid, cls.locale, cls.translation_group).where(
        cls.type_id == rtype.id
    )
    stmt = only_trashed(cls, filtered(columns, rtype, list(rtype.fields or []), filters))
    rows = (await db.execute(stmt)).all()
    if not rows:
        return []
    await _purge_ids(db, rtype, [row[0] for row in rows])
    purged = [Identity(row[1], row[2], row[3]) for row in rows]
    events.emit(db, *[events.purged(rtype, identity) for identity in purged])
    return purged
