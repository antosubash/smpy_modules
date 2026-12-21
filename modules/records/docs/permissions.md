# Records: permissions

Three static permissions, registered at boot: `records.view`, `records.edit`,
`records.manage_types`. Each `RecordType` also carries its own
`allowed_roles`, which narrows which roles may work with records of that type
on top of the static permission. An empty list means "any role holding the
static permission".

**Every type also has a framework permission, `records.type.<key>`.** Types
are created at runtime, after `register_permissions` has run, so these come
from a runtime permission source (`PermissionRegistry.add_source`, framework
0.0.36, upstream #334). The role editor lists them in the "records" group. On
a single-tenant host each label names the roles `allowed_roles` lets in,
for example `Records: Companies (restricted to editor)`. Granting one to a
role or a user admits the holder to that type even when
`allowed_roles` names none of their roles. It widens the narrowing and nothing
else: the static `records.view`/`records.edit` are still required. An install
that grants none of them has exactly the access it had before. On a
multi-tenant host the list holds every tenant's keys, unlabelled, and **a
grant is host-wide**: it applies to the type of that key in every tenant.
Seeing the cross-tenant key list (the role editor, `GET /api/permissions/`)
needs `permissions.view`; granting a key needs `permissions.manage`. Both are
host-level permissions, not something a tenant admin holds.

**Deleting a type does not revoke its `records.type.<key>` grants.** The key
leaves the role editor's list, but the framework never prunes a stored grant,
so a new type created later with the same key inherits every grant the old
one had. If a key is going to be reused for something sensitive, revoke the
grants first.

`allowed_roles` narrows, and narrowing has no exceptions: a caller holding
the `admin` wildcard is refused on a type whose `allowed_roles` is non-empty
unless `admin` is one of the roles listed. The wildcard does not count as
holding `records.type.<key>` either, although the `permissions` module copies
every registered key onto the admin role and the role editor shows them
ticked. An admin's API token scoped to `records.type.<key>` gets no per-type
access either: those grants come only from the owner's genuine grants. So an admin creating a restricted
type must list a role they actually hold, or else use `records.manage_types`
to edit `allowed_roles` back before they can work with its records. The same
list also governs what a delete elsewhere may do to this type's records: a
`cascade` or `set_null` relation pointing here is refused — reported as a
`restrict` blocker — for a caller the list excludes, and
`DELETE /api/records/types/{key}` (which purges every record of the type,
trash included) and an `orphaned: "discard"` schema edit are refused for them
too, `records.manage_types` notwithstanding.

**It narrows reads exactly as it narrows writes — same rule, same `403`.** A
caller the list excludes is refused every *record* surface of that type:

- `GET /api/records/types/{key}/records`, `…/records/{uuid}`, its
  `…/referrers` and its `…/revisions`;
- the admin screens over them — `/admin/records/{key}`, `/{key}/new` and
  `/{key}/{uuid}`;
- `GET /api/records/types` and the Record Types screen *omit* the type
  altogether, rather than listing a card that 403s when opened.

One thing stays visible, and it is about the schema rather than the records:
a **`records.manage_types` holder** reads `GET /api/records/types/{key}` —
with `…/revisions` and `…/export`, which are the same definition by other
routes — and opens the type editor at `/admin/records/types/{key}`, whatever
`allowed_roles` says. A manager locked out of the screen that edits
`allowed_roles` would be a one-way door. That is the whole exception: a
caller holding only `records.view` gets the same `403` on those three routes
as on every record surface of the type, because the definition names every
field and the `allowed_roles` themselves, and `TypeRead` carries a live
`record_count` of records they may not list.

A relation pointing *at* a narrowed type is a different question and is not a
refusal: an `?expand=` of it comes back `restricted` (see Relations), because
the caller is reading a record they are entitled to see that happens to point
somewhere they are not.

The role editor's list of per-type permissions is refreshed on the next
request after a type write in that worker, and otherwise within
`menu_refresh_seconds`. See operations, "The sidebar and the role editor".
