# Records: import and export

Records and type definitions both move as files. Everything below goes through
the same service code the UI and the API use — an import writes with
`create_record`/`update_record`, so revisions, index rows, `unique` and slug
claims and the per-type lock all behave exactly as they do for a single save.

| route | permission | notes |
|---|---|---|
| `GET /api/records/types/{key}/records/export?format=json\|csv` | `records.view` | streaming; takes the list screen's `filter`/`sort` (a refused one is the list's `400`, before any download starts), and `trashed=true` (which costs `records.edit`) |
| `POST /api/records/types/{key}/records/import` | `records.edit` | multipart `file=`, or a raw body with `Content-Type: application/json` / `text/csv` |
| `GET /api/records/types/{key}/export` | `records.view` | the type definition alone, shaped for the route below; narrowed by the type's `allowed_roles` unless the caller holds `records.manage_types`, exactly as `GET /types/{key}` is |
| `POST /api/records/types/import` | `records.manage_types` | `mode=create` (default) or `mode=update` + `expected_version` |

The record export **streams**. It walks the type keyset-paged by `id` in
batches of `reindex_batch_size`, on a session of its own, so a 100k-record
type is exported in constant memory rather than assembled in one list. (An
export with an explicit `?sort=` cannot be keyset-paged — the sort key lives
in an index table — and pages by `OFFSET` instead; it is meant for exporting a
*selection*, and the unsorted default is what a round trip should use.)

**What travels.** Each record carries `uuid`, `slug`, `locale`,
`translation_group`, `status`, `position`, `published_at` and `data`; `data`
is the lenient read, so defaults are filled in and a record stamped at an
older schema version exports under the current one. Relations travel as stored (`{"type": …, "uuid": …}`), never expanded.
The reserved `_orphaned` key, the audit columns, `version` and `is_deleted` do
not travel: they describe this install's copy of the row. `uuid` does, which
is what makes a round trip independent of autoincrement.

**CSV.** Columns are `uuid, slug, locale, translation_group, status,
position, published_at` and then one per declared field in declaration order;
import is header-driven, so order and missing columns are fine (a missing column means "leave it alone", an empty
cell means null). Values use the module's own wire forms — a `number` is its
decimal string, a boolean is `true`/`false`, a date is ISO. `multiselect`,
`json` and `media` cells are JSON-encoded; a relation is `type:uuid`, and a
to-many relation a JSON list of those. UTF-8 with **no** BOM, `\r\n` line
endings per RFC 4180.

> **CSV formula injection is escaped, losslessly.** A cell beginning `=`, `+`,
> `-`, `@`, a tab, a carriage return **or an apostrophe** is written with a
> leading apostrophe, which Excel and LibreOffice both read as "the rest of
> this cell is literal text" — so a `text` value of `=cmd|' /C calc'!A0`,
> chosen by anyone who can create a record, no longer runs in the spreadsheet
> of whichever admin clicked Export. Escaping the apostrophe *itself* is what
> keeps the round trip exact: the importer strips exactly one leading
> apostrophe from every cell, so a value that genuinely starts with one
> survives. **A plain negative number is the one exemption** — `-5`, `-5.25`,
> a negative `position` — because a spreadsheet evaluates it to itself and
> prefixing it turned every column of figures into `'-5`. Anything else that
> begins with a hyphen (`-1+1`, `-cmd`) is still escaped. The one cost is a
> CSV written **by hand** rather than exported — it carries no doubling, so a
> hand-typed `'12` imports as `12`.

**Import options** (query string, or multipart form fields, which win):

- `dry_run` — **`true` by default.** A dry run parses, validates and matches
  every row and returns the full report, writing nothing.
- `mode` — `upsert` (default; match, else create), `create`, `update`.
- `on_error` — `abort` (default) is all-or-nothing: the request's transaction
  is rolled back and the 422 carries the report. `skip` writes the valid rows,
  each under its own savepoint, and reports the rest.
- `match_by` — `uuid` (default), `slug`, or the key of a **`unique`** field.
  Matching on a non-unique field is refused rather than resolved arbitrarily.
  `slug` matches on the *canonical* slug — the cell is slugified first, the
  same way a write would store it, so a hand-written `Hello World` matches
  the record whose slug is `hello-world`. Matching on anything but `uuid`
  also refuses a row whose `uuid` already exists but whose match key found
  nothing: the record's slug or unique value has moved since the file was
  written, and creating it would collide on `uuid`.
- `force` — an update whose row carries no `version` is refused, because the
  export deliberately does not carry one; `force=true` accepts last-write-wins.
  The refusal is decided in the planning pass, so **a dry run predicts it**:
  the preview reports the row as failed rather than promising an update the
  apply would then refuse.
- `max_import_bytes` (a setting, 50 MB by default) refuses a larger body with
  `413` **before** parsing it — `Content-Length` first, and then while the
  body is read, so a chunked upload that declares no length is stopped at the
  first byte over the ceiling rather than buffered whole and refused
  afterwards.
- `max_import_rows` (a setting, 20,000 by default) refuses a file with more
  rows than that, also `413` and also before anything is written. The byte
  ceiling bounds the *file*; this bounds the *work*, because 50 MB is roughly
  1.7 M rows and that is hours inside one HTTP request — long past any reverse
  proxy's read timeout, at which point the client sees a 504 while the server
  keeps writing. A JSON file is counted exactly from the parsed document; a CSV
  is counted as it is read and the parse stops at the first row past the
  ceiling, because a quoted cell may contain newlines and there is no cheap
  exact count to check first.

The report is `{dry_run, mode, total, created, updated, skipped, failed,
errors: [{row, uuid, field, message}], errors_truncated, duration_ms}`, with
`created + updated + skipped + failed == total` and at most 200 errors listed.
**`skipped` is why re-importing an export is a no-op**: a row the record
already agrees with is not written at all, so versions do not move.

A row is refused for carrying `_orphaned`, naming an unknown field, pointing
at a relation target that does not exist, repeating a `uuid` already used
earlier in the same file, naming a `uuid` that belongs to another type or to
[another table set](collections.md#uuid-across-collections), matching a record in the trash
(restore or purge it first), naming a
[translation group it may not join](content-languages.md#export-and-import), or updating a record
without a `version`. **Every one of them is decided before anything is
written**, so a dry run and the apply that follows it report the same rows: a
check the write path could see and the planning pass could not is the one bug
this arrangement exists to prevent.

The handful of refusals that genuinely cannot be predicted — a slug two rows of
the same file both derive, which neither row can claim until the other is
written — are reported with **the row that failed**, not as row `0`.

**Type definitions.** `POST /api/records/types/import` with `mode=update` and
an `expected_version` routes through the ordinary `update_type` path, so
importing a definition onto a populated type is classified, dry-run and
refused with the same report — and answered with the same `force` /
`orphaned` — as the same change made in the schema editor.

**It writes what the file contains and nothing else.** Like `PUT
/types/{key}`, the update is built with `exclude_unset`: a definition that
does not mention `allowed_roles`, `is_public` or `translatable` leaves all
three as they are, rather than clearing them to the defaults. A file that
*does* name `allowed_roles`, and names a different list from the stored one,
costs the caller the type's own narrowing on top of `records.manage_types` —
widening a list you are outside of is a thing to ask for in the schema
editor, not a side effect of importing a file. An export re-imported onto the
install it came from sends the list already stored, so a round trip is
unaffected.

**`collection` travels with the definition.** It is a property of the
definition rather than of this install's copy of it — unlike `record_count` or
`version`, which is why those do not travel and this does. On a create, a name
this host has not declared is the same `422` `POST /types` gives; on
`mode=update`, a value that differs from the stored one is the same `409` `PUT
/types/{key}` gives, because a collection is assigned at creation and never
after. Dropped from the export, as it was, a collection-backed type landed on
the next install as a shared-tables type with no warning anywhere.

**From the command line** (from the repo root, like every entry point here):

```bash
python -m sm_records.cli export --type order --format json --out order.json
python -m sm_records.cli export --type order --format csv          # stdout
python -m sm_records.cli import --type order order.json            # dry run
python -m sm_records.cli import --type order order.json --apply
python -m sm_records.cli import --type order order.json --apply --app main:app --app-dir host  # + subscribers
```

`import` is a dry run unless `--apply`, takes `--mode`, `--on-error`,
`--match-by` and `--force`, and exits non-zero with the report printed when an
`abort` run is refused.
