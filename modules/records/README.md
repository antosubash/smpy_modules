# simple_module_records

Generic structured content for SimpleModule hosts: an administrator defines
**Record Types** — arbitrary named schemas, each an ordered list of typed
field definitions — from the admin UI, and performs full CRUD on their
**Records**, without a developer writing a module, a SQLModel table, or an
Alembic migration for each one.

The storage shape follows [YesSql](https://github.com/sebastienros/yessql) and
the content layer Orchard Core builds on it: every record of every type is a
row in one document table with its field values in a `JSON` column, and a
declared field is projected into a separate, typed, real SQL index table so
it stays genuinely queryable. See `docs/plans/2026-09-19-records-module-design.md`
in the source repo for the full design.

## Documentation

Start with [`docs/index.md`](docs/index.md), which says who should read what.
Each feature also has a page of its own, listed under [Topics](#topics).

- [`docs/user-guide.md`](docs/user-guide.md) — for administrators: every admin
  screen in the order you meet it, with the exact UI labels.
- [`docs/api-reference.md`](docs/api-reference.md) — every endpoint, the query
  grammar, the wire shapes, the error table and the file formats.
- [`docs/operations.md`](docs/operations.md) — install, migrations, settings,
  the CLI, health checks and the deployment constraints.
- [`docs/architecture.md`](docs/architecture.md) — for contributors: the
  document/index split, the schema-change pipeline and the extension points.
- [`docs/performance.md`](docs/performance.md) — what it costs at scale, and
  how to measure it yourself.

## Install

```bash
pip install simple_module_records
# With optional assigned-record notifications:
pip install "simple_module_records[notifications]"
# With seven records.* events for outbound webhooks:
pip install "simple_module_records[webhooks]"
```

Add `simple_module_records` to your host's dependencies; for an in-repo
checkout, resolve it from the workspace:

```toml
dependencies = ["simple_module_records"]

[tool.uv.sources.simple_module_records]
workspace = true
```

Then run `make migration msg="add records"` and apply it with `make migrate`.
The module's first revision is labelled `records`. Note that
`alembic downgrade records@base` does **not** remove only this module: the
revision chains off your host's current head, so that command rolls back
every revision beneath it as well. To drop this module's tables alone,
downgrade to the revision *before* the records one, or drop the eleven
`records_*` tables directly (plus the eight `records_c_<name>_*` tables of
each collection your host declares).

## Usage

Go to **Data → All record types** in the admin sidebar (`/admin/records`) to define a
type and its fields; a type that opts in gets its own entry there too. Each type gets a generic, schema-driven list screen and
form at `/admin/records/{key}` and `/admin/records/{key}/{uuid}` — one pair of
screens serves every type; nothing is generated per type.

The same operations are available as a JSON API under `/api/records`. Every
route on it requires a session and one of three [permissions](docs/permissions.md). A type
marked **`is_public`** additionally serves its *published* records to callers
with no session at all, under `public_route_prefix` — see
[Public read API](docs/public-read-api.md).

**If a field is not indexed, it is not queryable.** `data` is opaque storage;
no endpoint filters, sorts, or searches by extracting from it. A field must
be marked `indexed: true` on its type to be usable as a filter or sort key —
this is a deliberate hard rule, not a v1 limitation, and it is what keeps
performance a property of the schema rather than a cliff discovered under
load.

### Topics

- [Working with records](docs/working-with-records.md)
- [Settings](docs/settings.md)
- [Relations](docs/relations.md)
- [Public read API](docs/public-read-api.md)
- [Public forms and newsletters](docs/website-forms.md)
- [Permissions](docs/permissions.md)
- [Multi-tenancy](docs/multi-tenancy.md)
- [Data model notes worth knowing before you rely on them](docs/data-model.md)
- [Collections](docs/collections.md)
- [Content languages](docs/content-languages.md)
- [Changing a schema that already holds records](docs/schema-changes.md)
- [Import and export](docs/import-export.md)
- [Development](docs/development.md)

## Notifications (optional)

Install `simple_module_records[notifications]` and mount `NotificationsModule`
to notify assignees automatically when another actor updates a record.

- **Registered kind:** `records.assigned_changed` (registered at import time
  with English and German labels and localized title/body templates).
- **Recipient resolution:** reads `assignee_id`, `assigned_to`, and `owner_id`
  from `record.data` (single user ID or list/tuple of user IDs); falls back to
  `record.created_by` when none of those fields yield a valid ID. Self-updates
  (compared in canonical UUID form when applicable) are always skipped.
- **Access control:** every candidate is verified fail-closed against active
  account status, tenant membership (in multi-tenant mode), `records.view`, and
  the type's `allowed_roles` / `records.type.<key>` rules before delivery.
- **Coverage & suppression:** covers ordinary updates, status changes, bulk
  updates, revision restores, host-configured import updates (including CLI
  imports run with `--app`; standalone CLI imports without a principal registry
  skip notifications), and `on_delete=set_null` referrer rewrites. Internal
  public-submission bookkeeping (delivery marks, spam verdicts, subscription
  transitions, and subscriber list sync) suppresses assignment notifications.
  For public-submission types, ordinary admin-edit notifications use the opaque
  record UUID instead of `display_title` so submitted field values never leave
  the database via notifications.
- **Batching, deduplication & resilience:** recipients are sent in bounded
  500-recipient batches inside protective savepoints, deduplicated per record
  incarnation and version (`(type, uuid, id, created_at, version)`). When
  `simple_module_notifications` is uninstalled, unmounted on the booted app, or
  unavailable, notification writes degrade to a no-op without breaking the
  record update and without logging record contents or recipient IDs.

## API-version contract

`ModuleMeta.requires_framework` declares which `simple_module_core` versions
this module supports. Update the spec on each framework major bump after
verifying compatibility.
