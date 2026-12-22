# Records: changing a schema that already holds records

Every change to a type's fields is diffed against the current schema and
classified before anything is written — **additive**, **index-affecting**,
**restrictive** or **destructive** — and `POST /api/records/types/{key}/schema/preview`
returns that classification together with a dry run over every existing
record (trash included) so you can see what would break before saving.

- A **restrictive** change (a new required field, a narrowed type, a
  tightened constraint, a removed choice, a newly unique field) is refused
  with the report unless every record passes. Send `force: true` to apply it
  anyway: the failing records are **marked, not rewritten** — they read back
  with `invalid` naming the fields, and the scan stores the mark on each one
  as `invalid_since`, so the list badges them and `?filter=invalid:eq:true`
  is the worklist. Each record's next successful save clears its own mark;
  `POST .../schema/preview` with `rescan: true` ("Check records") re-derives
  the whole list, marking what now fails and unmarking what no longer does.
- A **destructive** change (removing a field) keeps the value on each
  record; it moves under the reserved `_orphaned` key on that record's next
  write. Re-adding a key that still holds orphaned values is refused until
  you choose `orphaned: "restore"` (the old values read back and index) or
  `"discard"` (they are dropped — the one bulk write the module ever does,
  and it touches only that sub-key).
- An **index-affecting** change (toggling `indexed`, changing an indexed
  field's type, re-pointing a `relation` at another type or flipping its
  `many`, or changing `display_field`) applies immediately and
  enqueues a rebuild: the field appears in the type's `reindex_pending` and
  refuses filters and sorts until the rebuild has moved its rows and cleared
  the entry. The rebuild runs as a background task after the request.
- `slug_field` changes never regenerate existing slugs — a slug is an
  address, and regenerating could break links or collide with a slug handed
  out since. Only records written after the change use the new pointer.

**A preview is `records.manage_types`, not `records.view` on the type.**
`POST .../schema/preview` deliberately opens to anyone who can open the schema
screen (§10), and its report lists up to ten failing records by `uuid` and
`display_title`. So a caller holding `manage_types` but outside a type's
`allowed_roles` sees those titles. That is pre-existing and intentional —
somebody editing a type's schema has to be able to see what their change would
break — but it is worth knowing before you use `allowed_roles` to hide titles
from an administrator: it hides them from the record API, not from a schema
preview of the type.

**A preview of a big type runs as a job.** The dry run validates every record
of the type, trash included, at roughly a thousand records a second — a few
seconds on a small type and minutes on a large one, with whatever proxy
timeout that implies. `POST .../schema/preview` therefore answers `200` with
the report up to `preview_sync_limit` records (5,000 by default) and
`202 {"job": "...", "status": "running"}` above it, running the scan after the
response. Poll `GET /api/records/types/{key}/schema/preview/{job}` for
`{status, checked, total, preview}`; the type editor does this once a second
and shows "Checked N of M…". A `404` from the poll means this process no
longer holds the job — the registry is in-memory and bounded, by design, since
§8.9 refuses to persist a report about records that may have changed — and the
answer to one is simply to preview again, which writes nothing.

Saving straight after a preview does not scan twice. `PUT /types/{key}` reuses
a completed job's report when it was taken against the same type, the same
proposed fields **and the same `version`** — the value the caller already has
to send as `expected_version` and which the save has already checked under the
type's row lock, so the schema the report describes is provably the schema
being changed. What that does not cover is records written in between, which
is what `preview_job_ttl_seconds` bounds (10 minutes by default); set it to
`0` to make every save run its own pass. A save with no matching preview, or
one resolving orphaned keys with `discard`, always runs its own.

Field keys are immutable: a "rename" is a remove plus an add, and is
treated as one. Every schema change writes a type revision;
`POST /api/records/types/{key}/revisions/{version}/restore` rolls back
through the same pipeline, so a rollback that would fail records is refused
like any other change.
