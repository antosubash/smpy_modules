# Records: working with records

## Sidebar entries

Every type is reachable through **Data → All record types**. Turn on
**Show in sidebar** in the type editor (`show_in_menu` on the API) to add a
child under that entry, labelled with the type's plural and using its icon.
The switch is off by default; the hub stays available for every other type.
With events installed, the personal **My registrations** entry is in the app
sidebar and keeps its `/admin/records/registrations/mine` URL.

It is **not a schema change**: no classification, no dry run, no revision and
no `schema_version` bump, exactly like `is_public`. It round-trips through
export and import with the rest of the definition.

The entries come from a per-request menu provider (framework 0.0.36,
upstream #340), so each request sees **its own tenant's** types. On a
multi-tenant host every organisation gets its own entries.

An entry is shown only to a caller who may open the page behind it. That means
`records.view`, and not narrowed out by the type's `allowed_roles` (no admin
bypass) unless they hold the type's `records.type.<key>`. An empty
`allowed_roles`, the default, means everyone with `records.view` sees it.

**The entry can lag by `menu_refresh_seconds` in a multi-worker host.** Each
worker caches a tenant's sidebar types for that long (5 seconds by default,
`0` to read on every page request). The worker that served your save drops its
cache at once. Nothing about the record data is affected, only which links the
sidebar shows.

## Choosing the list's columns

The record list shows, by default, Status, the type's first four indexed
fields (the display field is not repeated) plus the first media field,
Position, Published on and Updated. Its **Columns** menu picks any other set, up to eight declared fields
plus the record's own columns, in any order. A non-indexed field can be shown
too — every list row already carries its full `data` — but its header does
not sort, since only an indexed field is queryable.

The choice is written into the link as `?columns=key1,key2,...` (so a view is
shareable) and remembered per type in the browser's `localStorage` as that
viewer's default; a link that names its own columns wins, and **Reset to
default** clears both. `columns` is read by the list screen only — no JSON
endpoint takes it, and an export is always the full row.

## Acting on many records at once

`POST /api/records/types/{key}/records/bulk` takes
`{"action": "trash"|"restore"|"purge"|"publish"|"unpublish", "uuids": [...]}`
and an optional `expected_versions` map, and the record list exposes it as a
tick box per row plus a toolbar. Every record goes through the same service
call the single-record endpoint makes, so `allowed_roles`, the `on_delete`
cascade, slug and `unique` claims, revisions and events all behave exactly as
they do for one record.

**It is all-or-nothing.** If even one record refuses — a `restrict` referrer,
a stale `expected_version`, a type the caller may not write, a payload the
current schema no longer accepts — nothing is written and the `409` carries a
report naming each failing uuid with the status that record alone would have
answered. The admin UI renders that as a list with "deselect the ones that
failed", which is the point: a batch you cannot half-apply needs a refusal you
can act on. One request may name up to `max_bulk_records` (500) records.

`POST /api/records/types/{key}/records/trash/empty` purges the type's trash,
or — with the listing grammar's `?filter=` — the part of it a screen is
showing. It names nothing, so it is not bounded by `max_bulk_records` and is
set-based rather than a pass over records; it still publishes one
`RecordPurged` per record. In the UI it is the **Empty trash** button in the
Trash view, with filter-aware copy and the same typed-count guard the type
delete uses.

## Paging a large type

`GET /api/records/types/{key}/records` takes `?page=` and `?page_size=` as it
always has, and three parameters that exist because none of the above scales
past a type of a few thousand records. The same three are available on the
public read API.

| parameter | does |
|---|---|
| `?after=<cursor>` | returns the page *after* the row a previous page's `next_cursor` names, with no `OFFSET` |
| `?total=false` | skips the count query entirely: `total` comes back `null` |
| — | `total` is exact up to `max_count`; beyond it `total` is `max_count` and `total_capped` is `true` |

A page reads back as
`{items, total, total_capped, page, page_size, next_cursor}`.

**The grammar is bounded too.** `?filter=` is capped at `max_filter_terms`
(20) and an `in:` list at `max_in_values` (200); `?sort=` is deduplicated by
field — a repeated term cannot change an order the first one fixed — and then
capped at `max_sort_terms` (5) distinct fields. Over any of them is a `400`
naming the parameter, on the admin listing, the export and the anonymous API
alike: every term is another `EXISTS` or another `LEFT JOIN`, and unbounded
they were a `500` rather than a slow page. `?page=` is bounded at 1,000,000 —
an `OFFSET` past `max_count` has nothing left to find, and `?after=` is what
walks a type that large. The anonymous listing and stats take fewer still: 3
`filter` terms, one of them at most `contains`, under a 5 s Postgres statement
timeout (`400` `too_many_filters` / `too_many_contains`, `503` `query_timeout`;
#349).

**The count is bounded.** A page can stop after `page_size` matches; the
`COUNT` behind `total` never can, so a filter matching most of a large type
paid for all of it on every page of it. `total` is now exact up to `max_count`
(10,000 by default) and reported as that ceiling with `total_capped: true`
beyond it — the admin list renders that as "10,000+". A caller that does not
render the number should send `?total=false` and skip the statement.

**`?after=` is keyset pagination.** Read `next_cursor` off a page and send it
as `?after=` to get the next one; `null` means there are no more. The cost of
page 200 is then the cost of page 1, which `?page=200` is not — `OFFSET`
produces and discards everything before the page it wants. Walking a whole
type looks like:

```python
url = "/api/records/types/order/records?page_size=200&sort=-placed_at&total=false"
while url:
    page = client.get(url).json()
    handle(page["items"])
    cursor = page["next_cursor"]
    url = f"...&after={cursor}" if cursor else None
```

The cursor is opaque (base64 of the row's sort values and its id) but not
secret, and it carries a digest of the sort it was produced under. That digest
covers everything that changes what the value tuple *means*: the type, the
ordered `(field, direction)` list, whether the listing was the trash, **the
index kind behind each sort field** (so a field retyped from `number` to `text`
mid-walk invalidates the cursor instead of comparing a decimal against a
string), on the public API **the `?locale=` the listing was narrowed to**, and
**the tenant it was minted in**. Three things are a `400`: a cursor that does
not decode, a cursor replayed under a different sort — in any of those senses
— or against the trash or in another tenant, and
`?page=` and `?after=` sent together, which are two ways of asking for a page
and the server will not guess which one you meant. `?page=` stays for the admin
UI, which shows numbered pages up to the capped count and follows the same
cursor past it (`?after=` on `/admin/records/{key}`).

A full final page still returns a `next_cursor`; the request after it comes
back empty with `next_cursor: null`. That is one extra round trip at the end
of a walk and is the ordinary contract of cursor pagination — "fewer rows than
asked for" is the only end-of-data signal that survives a capped `total`.

## Counting records by group

`GET /api/records/types/{key}/records/aggregate` answers "how many records per
X" without pulling the records. It is a `GROUP BY` over the same index tables
the list reads, through the same filter grammar, so the numbers it returns are
the numbers the list would show.

| parameter | does |
|---|---|
| `?group_by=` | an indexed field, a virtual field an index provider projects, or a fixed column (`status`, `locale`, `slug`, `position`, `published_at`, `created_at`, `updated_at`, `display_title`, `invalid`) |
| `?metric=` | `count` (the default), `sum:<number field>`, or `min:<field>` / `max:<field>` over a number, date, datetime or text field |
| `?filter=` | repeats, and means exactly what it means on the list |
| `?locale=` | shorthand for `filter=locale:eq:<tag>` |
| `?reduce=` | read a maintained aggregate instead — see [Maintained aggregates](development.md#maintained-aggregates) |

```
GET /api/records/types/order/records/aggregate?group_by=state&metric=sum:total&filter=status:eq:published

{"group_by": "state", "metric": "sum:total", "stored": false, "updated_at": null,
 "total_groups": 2, "truncated": false,
 "groups": [{"value": "CA", "count": 2, "sum": "15.00000", "min": null, "max": null},
            {"value": "NY", "count": 1, "sum": "7.00000", "min": null, "max": null}]}
```

Worth knowing:

- Every value comes back as a **string**, `count` excepted. A group read from
  a maintained aggregate is text by construction, and the two readings have to
  be comparable without per-field coercion.
- Groups are ordered by count descending, then by value, and capped at
  `max_aggregate_groups` (1,000 by default) with `truncated: true` when the
  cap was hit. What is dropped is always the long tail.
- **A multi-valued `group_by` counts a record once per value it holds**, so
  the counts sum to more than the number of records. That is the same reading
  `filter=tags:eq:red` has, and the only honest one for "records per tag".
- The trash is never counted, and a record with no value for the field is in
  no group at all (it has no index row). A *fixed column* that is `NULL` does
  produce a group whose `value` is `null` — the column exists.
- Refusals are the filter grammar's: an unknown field is a `400`, a declared
  but unindexed one is a `400`, and one that is mid-rebuild is a `409` — the
  same three you get for filtering on it.
- **It is not on the anonymous read API, and will not be.** An anonymous
  aggregate is an oracle over rows the caller cannot read: `group_by=status`
  reports how many unpublished drafts a type holds, and a `min`/`max` asked
  repeatedly under different filters reconstructs individual values a row at a
  time. `records.view` plus the type's `allowed_roles` gate it exactly as they
  gate the record list.

## Media fields

A `media` field stores one file. When the host also installs the framework's
`file_storage` module, the editor shows it as a **picker**: the chosen file as
a thumbnail (images) or a file chip (name, size, type), **Replace…** and
**Remove**, and a **Choose file…** dialog that browses the media library page
by page, filters by name (server-side when the media API's list route declares
`q`, as file_storage's does from framework 0.0.36; otherwise the loaded page),
and uploads a new file in place (with a
progress bar; the upload is picked as soon as it lands). The record list shows
the type's first `media` field as a thumbnail column by default — an ordinary
column the **Columns** menu can hide or move.

What is stored is the file's **id**, the one `file_storage` returns — never a
URL; the picture's address is derived from it each time it is shown, so the
library can move without stranding a record. A value saved before the picker
existed (a pasted `https://` URL) stays valid and renders as a link. Deleting
a file in the media library does not touch the records that use it: the
editor and the list then say **File missing** and keep the id until someone
picks another file or removes it.

The browser talks to the media library's own API with the editor's session;
that module's permissions (`file_storage.upload`, `file_storage.download`)
decide what a person may list and upload. Records finds the API at startup by
the shape of its routes — it never imports `file_storage` — or takes it from
`media_api_prefix` (below). With no media library the field is the plain text
box it always was: paste an id or a URL.

On a public page the **Records list** block shows nothing for a `media` field:
`file_storage` does not serve files to anonymous visitors, so there is no
picture a visitor could load — see [Showing records on a page](#showing-records-on-a-page).

## Showing records' dates on an events calendar

With the optional `events` extra (`pip install simple_module_records[events]`, which needs
`simple_module_events`) records registers the source `records:dates` with the events module: an admin
enables it on a calendar (Calendars, **Sources**) and maps a record type to an indexed `date` or
`datetime` field (and an optional end field). Published, untrashed records show with their title; each
viewer sees only what records' own rules let them read (`records.view` and the type's `allowed_roles`),
and the public only types marked Public. Records runs without events: nothing of events is imported until
events loads `sm_records/events_extensions.py`, and the `@simple-module-py/events` import of
`sm_records/events-extensions.ts` is an optional peer that only events' own guarded glob loads (a vitest
import-graph test pins that no page or block reaches it). The contract behind it is
`sm_records.contracts.dated`.

The title of a record on the calendar is the record type's **display field** (there is no separate title
setting). On a calendar that is public, a type marked Public shows that display field to everyone, so do
not make an email address or another personal field the display field of a Public type.

## Showing records on a page

Pagebuilder is optional: records installs and builds without it. Install
`simple_module_records[pagebuilder]` to add **Records list** to the Puck editor
palette (category **Data**). The block requires pagebuilder **>=0.0.12,<0.1**.
It registers through `sm_records/pagebuilder-blocks.ts`, which only
pagebuilder's own `puck-blocks.ts` loads. As with news' `NewsFeed`, records
knows about pagebuilder; pagebuilder does not know about records.

Drop the block on a page and pick:

| prop | meaning |
|---|---|
| **Record type** | any type this account can see; one that isn't public is still selectable, and shows "(not public)" in the list |
| **Fields to show** | which of the type's declared fields render beyond the title, and in what order — nothing beyond the title by default |
| **Filter** | one `field:op:value` term, e.g. `status:eq:paid` — indexed fields only, same grammar as the admin list |
| **Sort** | one field, e.g. `-published_at` for newest first |
| **How many** | 1–50 |
| **Layout** | list, cards, or table |
| **Heading**, **Text shown when there are no records** | freely edited copy |
| **Link template** | `{slug}` / `{uuid}` placeholders; blank means the title isn't a link |
| **Public API prefix** | advanced — only touch it if `public_route_prefix` (above) has been changed from its default |

**Only a public type's records ever reach a visitor.** The block fetches from
the anonymous read API (`GET {public_route_prefix}/{type_key}`), so a type
that is not (yet) marked `is_public` renders the empty state on the live site
— the editor additionally shows *why*, with a "only public types render on
the site" hint that a visitor never sees. The `typeKey` picker still lists
every type on purpose: it is what lets an author build the block ahead of
flipping the type public, and see the hint rather than a confusing blank
result.

**A `media` field renders nothing on the site** unless the host's media
library serves files to anonymous visitors, which `file_storage` does not: its
routes are not exempt from authentication and its download also requires
`file_storage.download`. The anonymous API says which case it is in
(`media_url_template`, [Public read API](public-read-api.md)); when it is set,
the field renders as an image. The block's **Fields to show** says so under
every `media` field, so a ticked field that shows nothing is not a surprise.

**The public API never expands a relation** (see [Relations](relations.md)), so
a `relation` field shown in the widget renders as its stored `type:uuid`, not
a linked title — the block's own field help says so. Everything else formats
the way the admin list does: booleans as `✓`/`–`, dates and datetimes in the
visitor's own locale, `select`/`multiselect` through their configured labels.

The block renders identically in the editor's live preview and on the
published page — both call the same anonymous endpoint with the same query,
so what an author sees while building the page is what a visitor gets.
