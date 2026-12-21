# Records: collections

Off by default, and off for every host that does not write a line of Python to
turn it on. A **collection** gives one Record Type (or several) its own
document, revision and index tables instead of sharing the global ones — the
escape hatch for a type that dwarfs the others.

## Declaring one

The tables have to exist in the host's Alembic history, so a collection cannot
be a setting read from the database at boot. It is declared in code, in a
module the host imports **before** `create_app`:

```python
# host/records_collections.py
from sm_records.collections import declare_collection

declare_collection("events")
```

```python
# host/main.py
import records_collections  # noqa: F401 - declares this host's collections

app = create_app(settings)
```

That call builds a full table set on the module's metadata with the prefix
`records_c_events_`: `record`, `revision` and the six index tables. Each one is
built by the same factory that builds the global set, so it is identical in
shape modulo the prefix — same columns, same indexes, same partial unique slug
index, same foreign keys pointing at the collection's own record table. The
host then autogenerates **one migration** for the new tables, exactly as it did
for the module itself:

```
alembic -c host/alembic.ini revision --autogenerate -m "records events collection tables"
alembic -c host/alembic.ini upgrade heads
```

The host's `alembic/env.py` has to import that declaration module, or
autogenerate cannot see the tables. In this repo `host/alembic.ini` sets
`prepend_sys_path = %(here)s` and `env.py` imports `records_collections` when
it exists.

A name must match `^[a-z][a-z0-9_]*$`, be at most 22 characters (it is a
table-name prefix, and the longest index built on it —
`ix_records_c_<name>_record_type_status_position` — has to fit inside
Postgres's 63-byte identifier limit, which at 22 it exactly does), and not be one of `default`, `global`,
`records`, `type`, `index`, `reduce`. Declaring the same name twice is a no-op;
declaring one **after** the app has been built is a `RuntimeError`, because
those tables are in no migration and every write to them would be a
`no such table` found at runtime instead.

## Assigning a type to one

`POST /api/records/types` takes `collection`, and that is the only request that
may set it:

```json
{"key": "event", "label": "Event", "collection": "events", "fields": [...]}
```

An undeclared name is a `422` naming what *is* declared. Omitting it — or
sending `null` — puts the type in the shared tables, which is what every type
created before this existed carries.

**Moving a type between collections** (#82) is `PUT /api/records/types/{key}`
with a changed `collection` (`null` is the shared tables). The type's records,
trash included, their revisions and their six kinds of index rows are copied
into the target set and deleted from the source **inside the request's one
transaction** — a failure anywhere rolls the whole move back, which is the
rollback story. Nothing else has to change, and that is what makes the move
safe: a relation names its target by `(uuid, type)` and both survive, so
inbound references, `?expand=`, the referrers panel and `restrict` follow the
type to its new tables untouched; the type's own outbound references are index
rows and move with it; the reduce table, type revisions, settings and
permissions are global and keyed by type id. What changes is every row id, so
an `?after=` cursor taken before the move should be dropped, and a host
reading the tables directly gets a `RecordTypeMoved` event after the commit.

The move is refused before a row is written when the target is undeclared
(`422`), and with a `409` when `expected_version` is stale, when it is sent
together with a schema change (two requests), while a reindex of the type is
outstanding, or when one of its uuids is already in the target set. An echo of
the current value is not a move, so a client that sends back the whole type it
just read still saves.

**Concurrent writes.** Two moves of one type cannot both run: the second fails
the version guard (`409`). A record write that loaded the type before a move
committed is refused with a `409` to retry, because the type lock re-reads
`collection` once it is held — otherwise it would write into the tables the
type just left. The same holds for every lifecycle operation: a trash, restore,
purge or empty-trash takes the type lock before touching a row (a trash locks
every type its `cascade`/`set_null` relations can reach, in id order), so one
racing a move either runs entirely before it — and is moved with the type — or
waits for it and is refused with a `409`; a purge never reports success for a
record the move carried away. A record already purged or restored by a
concurrent request is a `404`/`409`, not a second event. A `mode=update` type import refuses a changed
`collection` with a `409` — a file must not move a type on the side. The type
editor shows the collection read-only once the type exists: a move is an API
operation, not a by-product of saving the form.

## What stays global

`records_type`, `records_type_revision`, the reduce table, the settings, the
permissions, the health check and the CLI. The reduce table in particular:
a reduce row is a *fold* keyed by `type_id` with no `record_id` to partition
on, so a collection would gain nothing from its own copy and gain one more
table to rebuild. The CLI takes a type and follows its collection.

## Relations across a collection

They work in both directions, and nothing about declaring a relation mentions
a collection. A `relation` names its target by `(type, uuid)`, the **target
type** decides which tables are read, and `on_delete` — `restrict`, `set_null`
and `cascade` alike — crosses the boundary like any other edge.

Two consequences are worth knowing:

- **"Who references this record" asks every table set.** A reference row lives
  in the *referrer's* collection tables and names `target_uuid` +
  `target_type_id`, so the rows pointing at one record are scattered across
  every set that holds a type relating to it. The referrers query is a loop —
  one indexed lookup per declared collection plus one for the global set —
  rather than a `UNION`, because the ids a reference table returns are ids in
  *its own* record table and a union would merge them and lose which is which.
  That is a query per declared collection on the delete path and on the
  referrers panel; it is the cost of the partition, and it is why collections
  are a per-type escape hatch rather than a default.
- **`?expand=` is still one batched query per hop.** The target type decides
  the table, so expanding a field that points into a collection reads that
  collection's record table once for the whole page.

## `uuid` across collections

**A record's `uuid` is unique across every table set of its tenant**, and both
halves of that are enforced rather than assumed.

The database enforces uniqueness only *within* a table and a tenant — each
record table carries its own `(tenant_id, uuid)` unique index, and no
constraint spans tables — so the rule is
held by the write path: `uuid4` for everything the writer and the seeder
create, and an explicit check for the one writer that keeps an identifier from
outside. **The importer preserves a file's `uuid` verbatim** (that is what
makes a round trip idempotent), so importing a global type's export into a
collection type used to plant a duplicate deterministically. It now refuses the
row:

```
uuid 9d0c… already exists in collection 'events'; a record's uuid is unique
across every table set, so a file cannot create a record under one that is
already in use
```

It is a row error, so `on_error=abort` refuses the whole file before writing
anything and `on_error=skip` reports the row and imports the rest, and the
**dry run predicts it** like every other row error. A host that declares no
collection pays nothing for the check: there is no other table set to ask.

**Moving a type's records into a collection is therefore purge-then-import,
in that order.** Export the global type, delete it (which purges its records),
create the type again with `collection=`, then import. Importing first and
deleting afterwards is the sequence the refusal is about.

Independently of the data, everything that resolves a record by uuid keys on
**`(target_type_id, target_uuid)`** and takes its table set from the declared
type — the referrer query, `referrer_count`, the delete plan's `restrict`,
`set_null` and `cascade` walks, the relation write check and `?expand=`. So a
duplicate that somehow exists (a hand-written row, a restore from a backup
taken before this rule) cannot make a delete cascade into an unrelated record
or a relation write be refused against a record that is exactly what it claims
to be.

## Inert when unused

With no `declare_collection` call, the module's metadata holds exactly the
tables it held before collections existed, `alembic check` reports no
operations beyond the one nullable `records_type.collection` column,
`tables_for` always returns the global set, and the query layer runs the same
statements it always did. There is one migration such a host applies (the
column) and one it can skip (whatever tables a *different* host's collections
needed).
