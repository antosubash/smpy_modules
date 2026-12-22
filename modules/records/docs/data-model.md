# Records: data model notes worth knowing before you rely on them

- **`number` fields are stored with five decimal places, and that contract is
  approximate on SQLite.** The index column is `Numeric(19, 5)`; a value the
  index would round is refused on write rather than silently stored with the
  payload and index disagreeing. SQLite has no native decimal type, so
  SQLAlchemy stores `Numeric` there as a floating-point `REAL` — exact on
  Postgres, approximate on SQLite. Callers wanting more precision want a
  `text` or `json` field instead.
- **Some field keys are reserved.** A field may not be keyed `_orphaned`, nor
  after any column a record already has — `id`, `uuid`, `type_id`, `data`,
  `schema_version`, `version`, `status`, `slug`, `locale`,
  `translation_group`, `display_title`, `position`,
  `published_at`, `created_at`, `updated_at`, `created_by`, `updated_by`,
  `is_deleted`, `deleted_at`, `deleted_by`, `tenant_id`. The query layer resolves those
  names against the record row before the type's own fields, so such a field
  would index correctly and then be filtered and sorted from the wrong data.
  The list is derived from the model, so it cannot drift.
- **A `relation` field is always indexed**, whatever the checkbox says: the
  flag is normalised on, exactly as `unique` is. `on_delete` is enforced by
  asking the reference index who points at a record, so an unindexed relation
  would accept `restrict`/`set_null`/`cascade` and enforce none of them.
  Indexed relations count against `max_indexed_fields_per_type`.
- **`allowed_roles` narrows reads and writes the same way: a `403`.** What is
  *redacted* rather than refused is a reference **to** a narrowed type from a
  record the caller may read — an `?expand=` of it comes back `restricted`,
  and a referrer of one is counted in `total`, reported in `hidden` and left
  out of `items`. That is not a weaker rule applied to the same resource: the
  caller is reading a record they are entitled to see that happens to point
  somewhere they are not, and asking that type directly is still a `403`.
- **`display_field` must point at a `text`, `select`, `email`, `url`,
  `integer`, `number`, `date` or `datetime` field, and `slug_field` at a
  `text`, `select`, `email` or `url` one.** The rest do not stringify into
  anything a title or an address should be.
- **`required` on a `text`, `longtext`, `email`, `url` or `select` field is
  not satisfied by `""` or whitespace.**
- **The trash is enumerable**: `GET /api/records/types/{key}/records?trashed=true`
  returns only that type's soft-deleted records, with `total` counted the same
  way and the usual filters and sorts. It needs `records.edit`, not merely
  `records.view` — enumerating the trash is how anything gets restored.
- **`unique` is enforced by the application, not by a database constraint.**
  The index tables are shared across every field of a kind, so a partial
  unique index naming a runtime-chosen field key isn't possible. A `unique`
  field is checked with a `SELECT ... LIMIT 1` inside the write's transaction —
  among the records that are not translations of the one being written, see
  [Content languages](content-languages.md#what-this-buys-and-what-it-costs) — and writes to the
  type are serialized to close the check-then-act race between two concurrent
  creates: a row lock on the type on Postgres, and a write against the type row
  — which takes SQLite's `RESERVED` lock — on SQLite, where `FOR UPDATE` locks
  nothing. This is "unique enforced at the cost of serializing writes on that
  type," not a database-level uniqueness guarantee. **Both halves are
  measured**: twenty concurrent creates of one value on Postgres and eight on
  SQLite each store exactly one row and refuse the rest with a `409` — see
  [`docs/postgres-2026-09-21.md`](postgres-2026-09-21.md) § 4.
- **A write costs fewer SQL statements on Postgres than on SQLite, and the
  difference grows with the number of indexed fields.** `write_index` batches
  its index rows into one `INSERT` per *kind table* on Postgres and one per
  *row* on SQLite, so a create is 10 statements against 13 on the demo
  `company` type and 7 against 14 on a type with eight indexed `text` fields.
  Nothing else in the module differs: every other statement count, and every
  plan shape, is the same on both. Any "N statements per write" figure quoted
  elsewhere is SQLite's.
