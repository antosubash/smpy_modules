# Records: development

```bash
uv sync --extra dev
uv run pytest
```

## Running the suites against Postgres

Both suites default to SQLite — in-memory for the unit tests, a reused file
for the perf measurements — and both take an opt-in URL instead. CI is
unchanged by either; nothing is selected unless the variable is set.

```bash
# unit suite: a real database, emptied (TRUNCATE ... RESTART IDENTITY) per test
cd modules/records
SM_TEST_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/records_unit \
  uv run pytest -q

# perf suite: a seeded database, measured instead of the SQLite file
RECORDS_PERF_N=20000 RECORDS_PERF_URL=postgresql+asyncpg://postgres@localhost:5432/records_perf \
  uv run pytest -q -s -m perf tests/perf
```

`SM_TEST_DATABASE_URL` is the repo-wide name — `pagebuilder` and `news` read
the same variable, through the same `tests/pg_support.py` at the repo root, so
one export runs all three suites on one database. **`RECORDS_TEST_URL` still
works** and is read as an alias when `SM_TEST_DATABASE_URL` is unset; the
Postgres CI job and the 2026-09-21 study both name it.

Create the databases first; neither variable creates one. The perf suite needs
permission to `CREATE DATABASE`, because the measurements that mutate their
database run against a `CREATE DATABASE ... TEMPLATE` copy and drop it
afterwards — the Postgres equivalent of the SQLite branch copying the file.

`tests/test_postgres_lock.py` runs **only** when `SM_TEST_DATABASE_URL` (or
its `RECORDS_TEST_URL` alias) names a Postgres database: it is the concurrency proof for the `SELECT ... FOR UPDATE`
branch of the per-type lock, which cannot be reached on SQLite.
`tests/test_unique_concurrency.py` and `tests/test_reindex_runner_locking.py`
are its counterparts and stay on a SQLite file whatever the variable says,
because what they pin is the other branch.

The e2e suite picks its database from `SM_DATABASE_URL`, which
`playwright.config.ts` passes through when it is set:

```bash
SM_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/records_e2e \
  npx playwright test tests/e2e/records-*.spec.ts
```

`tests/e2e/start-test-server.sh` empties whichever database that names —
deleting the file for SQLite, dropping and recreating the schema otherwise —
before running the migrations.

Results of the last full Postgres run are in
[`docs/postgres-2026-09-21.md`](postgres-2026-09-21.md).


## Rebuilding the index by hand

The rebuild normally runs as a background task right after the schema change.
If a worker was restarted mid-way, the field stays in `reindex_pending` and
`/health/ready` degrades once an entry is older than
`reindex_stale_after_seconds`, naming the type (as `tenant/key`) and fields —
on a multi-tenant host the detail gives counts only and the names go to the
`sm_records.health` log at INFO ([operations](operations.md#health-checks)).
Run it yourself from the repo root:

```
python -m sm_records.cli reindex                       # every tenant's types with pending keys
python -m sm_records.cli reindex --type KEY            # one type, in tenant `default`
python -m sm_records.cli reindex --type KEY --tenant T # one type, in tenant T
```

Every subcommand takes `--tenant` (default `default`), and
`python -m sm_records.cli tenants` lists the tenants that hold types — see
[docs/operations.md § The CLI](operations.md#the-cli).

It is idempotent and resumable — index rows are derived from the stored
payloads, so running it twice converges.

## Subscribing to what records do

The module publishes domain events on the framework's bus, and subscribes to
nothing. A host handles them in its own `register_event_handlers`:

```python
from simple_module_core.events import EventBus
from sm_records.contracts.events import RecordTypeChanged, RecordUpdated


class MyModule(ModuleBase):
    def register_event_handlers(self, bus: EventBus, app=None) -> None:
        bus.subscribe(RecordUpdated, self.on_record_updated)
        bus.subscribe(RecordTypeChanged, self.on_type_changed)

    async def on_record_updated(self, event: RecordUpdated) -> None:
        # event.type_key, event.tenant_id, event.uuid, event.version,
        # event.status_before/after — the handler runs bound to event.tenant_id
        ...
```

The set is `RecordCreated`, `RecordUpdated`, `RecordTrashed`,
`RecordRestored`, `RecordPurged`, `RecordTypeChanged`, `RecordTypeDeleted`
and `RecordTypeMoved`
— see
[docs/architecture.md § Extension points](architecture.md#extension-points)
for what each carries and why. Seven properties are worth knowing before you
rely on them:

- **Every event carries `tenant_id`.** A key and a uuid are unique only
  within a tenant, so `(tenant_id, type_key, uuid)` names a record. It is
  `"default"` on a single-tenant host. The handler runs with that tenant
  bound, so it can read the record back through the ORM as it is.
- **They arrive after the commit.** The write is already visible to any
  session by the time a handler runs, and a request that rolled back publishes
  nothing.
- **Bulk paths speak in records.** An import publishes one event per row that
  wrote (a dry run publishes none), a delete that cascades publishes one per
  record it reached — with `cascaded_from` naming the record the operator
  actually asked about — and deleting a type publishes one `RecordPurged` per
  record before the `RecordTypeDeleted`.
- **They carry identifiers, not payloads.** Read the record if you need its
  content. The exception is `RecordPurged`, which is the one event whose
  subject is gone — and even that one carries identity (`uuid`, `locale`,
  `translation_group`) rather than the payload, because a type delete is
  set-based and never instantiates the rows it removes.
- **Handler failures are the bus's business, not yours to be careful about.**
  `EventBus.publish` gathers with `return_exceptions=True` and logs; a
  subscriber that raises does not take the write down, and does not stop the
  other subscribers.
- **A command-line write reaches them only with `--app`.** `python -m
  sm_records.cli seed` and `import --apply` run outside your app, so they have
  no bus unless you name it: `--app main:app --app-dir host` runs the app's
  lifespan (not its server) around the write and publishes on its bus. Without
  it the command warns on stderr and writes anyway. See
  [docs/operations.md § Event subscribers](operations.md#event-subscribers---app).
- **They run inline at commit.** An HTTP write publishes when the request's
  session commits, before the response is sent, so a subscriber's own time is
  added to that request. None in this repository subscribes, and a publish
  with no subscriber costs under a microsecond; a slow handler should hand its
  work to a task of its own rather than make every record write wait for it.

`RecordTypeChanged` is the one to reach for if you register an index or reduce
provider: `index_affecting_keys` names the fields whose stored shape just
moved, which is what the "run the CLI afterwards" note below is asking you to
notice by hand.

## Extending the index

The built-in projection writes one index row per field marked `indexed: true`.
An **index provider** is the seam for everything a schema cannot express — a
computed bucket, a normalised sort key, a value denormalised from a related
record. It is a callable `(record, record_type) -> Iterable[IndexEntry]`, and
the keys it declares as `VirtualField`s become filterable and sortable on
every type's records:

```python
from sm_records.index import IndexEntry, IndexKind, VirtualField, register_index_provider


def price_bucket(record, rtype):
    price = (record.data or {}).get("price")
    if price is not None:
        yield IndexEntry(IndexKind.NUMBER, "price_bucket", int(float(price)) // 100)


register_index_provider(price_bucket, fields=[VirtualField("price_bucket", IndexKind.NUMBER)])
```

`?filter=price_bucket:gte:1` and `?sort=-price_bucket` then work like any
declared indexed field: same operator matrix per kind, `many=True` for a key
that projects several rows per record (`eq` matches any of them, `ne` none of
them), and the same truncation re-check on text. Those six names, plus
`IndexProvider` (the callable's type, for annotating one) and `virtual_fields`
(every provider-projected key, by key), are the whole public surface of
`sm_records.index` — its `__all__`; the writer, the query builder and the
rebuild are internals.

Register at import time or from your module's `on_startup` — anywhere before
the first record is written. The registry is process-global, so every worker
must run the same registrations, and the built-in provider is always first and
cannot be removed.

A few consequences worth knowing before you use it:

- **A virtual key must be a field key, and one nothing else resolves first.**
  `register_index_provider` refuses a key that does not match
  `^[a-z][a-z0-9_]*$`, is over 64 characters, or names a record column or
  fixed filter column (`status`, `slug`, `position`, `created_at` …) — the
  query grammar resolves those before it ever looks at the registry, so such
  rows would be written on every save and never be readable. The refusal is a
  `ValueError` at registration: your code is what registers it, and there is a
  person reading the traceback.
- **A virtual key is global, so a type may not declare a field of the same
  key.** Saving a type with one is a 422 naming it. The type editor cannot
  grey the key out — what a host registered is not knowable to the browser —
  so a 422 on save is the contract. Registering a provider whose key collides
  with a field some type *already* declares is not retroactive: that type
  keeps working, its own definition wins the filter grammar, and the collision
  is logged once per type. (Taking a stored type offline because of a deploy
  elsewhere is not a trade this module makes.)
- **The rows must match what you declared.** An `IndexEntry` whose `kind`
  disagrees with the `VirtualField` registered for that key is dropped and
  logged once per provider and key, because it would land in a table no filter
  over that key reads — a key answering `is_null: true` for a record that has
  a value.
- **`REF` entries are load-bearing, and cannot be invented.** They are how
  `on_delete` is enforced and what the "what references this?" panel reads, so
  a `REF` entry naming a `target_type_id` that is not a record type is dropped
  too: a provider projects rows, it does not get to make unrelated records
  undeletable.
- **Changing what a provider projects does not mark anything.** A provider is
  code the host deploys, not a schema edit this module can see, so no
  `reindex_pending` entry appears and no filter is refused while the rows are
  stale. Run `python -m sm_records.cli reindex` after deploying a changed
  provider — or after registering a first one against existing records.
- **A provider that raises does not take the write down.** The failure is
  logged with the provider's qualified name and the record's uuid, that
  provider contributes no rows for that record, and the other providers and
  the write itself carry on. A broken host extension must not make every
  record unsaveable; its rows come back on the next reindex.

## Maintained aggregates

An index provider makes a record *queryable*; a **reduce provider** keeps a
running aggregate of the whole type, updated on every write. It is the answer
to one problem only — a `GROUP BY` over a type so large that the live
[`/aggregate`](working-with-records.md#counting-records-by-group) has become too slow — and it is opt-in per provider,
because it buys that speed with a second source of truth.

```python
from decimal import Decimal

from sm_records.index import ReduceSpec, register_reduce_provider

register_reduce_provider(
    ReduceSpec(
        key="orders_per_state",
        group_by=lambda record, rtype: (record.data or {}).get("ship_state"),
        value=lambda record, rtype: Decimal((record.data or {}).get("total") or 0),
        value_label="total",
    )
)
```

Read it back with `GET …/records/aggregate?reduce=orders_per_state`, which
returns the same shape as a live aggregate plus `stored: true` and
`updated_at` — so a caller can ask the same question both ways and compare.

**What `metric` says.** A live aggregate's `metric` echoes what you asked for,
and `sum:<x>` there names a **field**. A stored one has no field — it has your
`value` callable — so it reports the spec's own description: `"count"` when
the spec declares no `value`, `"sum:<value_label>"` when it declares one and
labels it, and the bare `"sum"` when it does not. `value_label` is free text
naming the quantity being folded; with `value_label="total"` above, both
readings of the example answer `metric: "sum:total"`, which is what makes the
two comparable at a glance.

**Delta, rebuild, verify.** The three exist together and none of them is
optional:

- **Delta.** `write_index` computes what the record contributed *before* the
  write and what it contributes after, and applies the difference with
  `UPDATE … SET count = count + :d` inside the same transaction. The database
  does the arithmetic, so two writers cannot both read `7` and both store `8`.
  On SQLite the per-type write lock already serialises them; on Postgres the
  row `UPDATE` does. An edit that does not move the record costs no statement
  at all, and an install with no spec registered costs exactly what it did
  before this existed.
- **Rebuild.** `python -m sm_records.cli reindex --type KEY` (and the reindex
  button, and any schema-triggered rebuild) throws the type's stored groups
  away and recomputes them from the records. The table is therefore never more
  than a cache of something the documents already say.
- **Verify.** `python -m sm_records.cli reindex --verify [--type KEY]`
  recomputes every spec and reports each `(type, key, group)` whose stored row
  disagrees. Exit code `1` on drift, `0` clean, so it works as a deploy gate
  or a cron check. Design §7.5's objection to a maintained aggregate was that
  it can drift; the answer is not that it cannot, it is that **drift is
  detectable**. A verify run *in this process* also degrades `/health/ready`
  with a `reduce_drift` detail until the next clean verify or rebuild; a CLI
  verify is a different process and reports on its own stdout instead.

The transitions, each of which has a test:

| event | what moves |
|---|---|
| create | `+1`, `+value` into the new group (insert on the group's first sight) |
| update, same group | `+new − old` on `sum` only; no count change |
| update, new group | `−1 −old` on the old group, `+1 +new` on the new one |
| soft delete (trash) | `−1 −value`; a trashed record is **not** counted |
| restore | `+1 +value` |
| purge of a trashed record | nothing — it was decremented when it was trashed |
| delete the type | every group of every spec on it is removed |

A group whose count reaches zero is deleted rather than left at zero, so the
table is exactly the set of non-empty groups — which is what makes it
comparable to a fresh recompute row for row.

Other things to know before you register one:

- **A reduce key is a virtual key.** Same rules as a `VirtualField`: it must
  match `^[a-z][a-z0-9_]*$`, may not name a record column or fixed filter
  column, has one owner, and is refused as a declared field key on save.
- **Registering a spec marks nothing.** A provider is code you deploy, not a
  schema edit this module can see, so no `reindex_pending` entry appears and
  the table simply has no rows for the new key. Run
  `python -m sm_records.cli reindex --type KEY` after deploying one, or after
  changing what an existing one folds on. Until then the live `/aggregate` is
  unaffected either way.
- **Every worker must run the same registrations.** The registry is
  process-global; a worker that skipped the registration writes no deltas, and
  what it writes goes missing from the stored aggregate until a rebuild.
- **`group_by` returning `None` means "no group"**, not an "unknown" bucket.
  `value` returning `None` means zero contribution — the record still counts.
- **Groups are stored as text, truncated at 512 characters**, which is the
  same cut `text` index values take. A spec grouping on free prose will merge
  groups that differ only after the cut; group on something bounded.
- **One row per group is the cost.** A spec whose group is effectively unique
  per record gives you a stored table as large as the type, maintained on
  every write, for no benefit. That is a design mistake no implementation here
  can fix.
- **A destructive schema change rebuilds them.** Discarding a deleted field's
  orphaned values rewrites every payload of the type, which is the one thing
  other than a record write that can move what a spec folds on — so that pass
  rebuilds the type's maintained aggregates before it returns.
- **A spec that raises contributes nothing and is logged.** The write itself
  is never taken down by a host's extension — but a failure on the *old* side
  of a delta leaves a group over-counted until the next rebuild, which is
  exactly what `--verify` is for.

## Demo data

`sm_records.seed` writes a small US-flavoured business dataset — five Record
Types (`company`, `contact`, `product`, `store`, `order`, with relations
between them) and however many records you ask for — through the real
services, so a seeded install has the same index rows, revisions and
relation checks a hand-built one would. Run it from the repo root:

```
python -m sm_records.cli seed                         # 5000 records, seed 42
python -m sm_records.cli seed --records 2000 --seed 7  # a smaller, different run
python -m sm_records.cli seed --reset                  # purge the demo types first
python -m sm_records.cli seed --tenant acme            # into tenant acme (default: default)
python -m sm_records.cli seed --database-url sqlite+aiosqlite:///path/to.db
```

On a host that declares the `events` [collection](collections.md) the seeder adds
a sixth type, `event`, in that collection: a `datetime`, a `select` and a
`venue` relation pointing at the **global** `store` type, so the demo dataset
exercises a relation across a collection boundary. On a host that declares no
collection the type is skipped entirely and the dataset is exactly what it
always was.

`--records` is the *total* across all the types (roughly 5% company / 25%
contact / 15% product / 45% order / 10% store, minimum one each; `event` takes
5% proportionally from the five where it exists, so `--records N` still means
N). It is
deterministic for a given `--seed`; re-running without `--reset` tops up the
dataset with more records, and unique fields (`contact.email`, `product.sku`,
`order.order_no`) stay collision-free because their values are keyed off each
type's current record count, not the seed alone. `--reset` hard-deletes the
demo types and everything in them (including the trash) before reseeding.

On an install with more than one `content_locale`, the seeder also marks the
`company` type `translatable` and gives roughly a tenth of the companies a
sibling in the second locale, so a multilingual host has something for the
Languages panel and for `?locale=` to show. On a single-locale install it does
none of that and writes exactly the dataset it always did.

Every record goes through `services.records.create_record`, so this is the
slow path, not a bulk insert — 10,000 records took **1 minute 46 seconds
(94 records/s)** on SQLite in testing, and the rate no longer falls away as
the dataset grows now that the `unique` check is an existence test rather
than a `COUNT` over the whole type (see [docs/performance.md](performance.md)).
The run finishes with one `ANALYZE` pass over the module's own tables: a bulk
load is exactly the state SQLite has no planner statistics for, and a seeded
database's first act is to be queried. For an in-process caller (a test, a
perf harness) that already has a `db_state`/`settings` pair, call
`sm_records.seed.seed_database(db_state, settings, records=..., seed=...,
reset=...)` directly instead of shelling out.
