# Records: relations

A `relation` field stores `{"type": "<type_key>", "uuid": "<record uuid>"}` —
and a row in the reference index, which is what makes both directions cheap.

**Forward: `?expand=`.** `GET /api/records/types/{key}/records` and
`…/records/{uuid}` take `?expand=field_a,field_b` and resolve those relation
fields, one batched query per named field for the whole page.
Each reference comes back under `expanded[field_key]`, in payload order, in
exactly one of three states:

- **resolved** — `display_title`, `slug` and `status` are filled;
- **dangling** — the target is in the trash, gone, or not a record of the
  type the field declares; `display_title` is `null`. A restorable delete must
  not break what references it, so this is a flag rather than an error or a
  dropped entry. A to-many entry that is not a reference at all (a `null` left
  by a payload written before that was refused) keeps its slot as one of
  these, because `expanded[key]` is rendered positionally against `data[key]`;
- **restricted** — the target's type narrows `allowed_roles` past the caller.
  Nothing but the uuid the caller already holds in `data` comes back.

A key that is not a relation field of the type is a `400` naming it. The
admin list and record editor always expand every relation column they render,
to depth one, so "opt-in" describes the API rather than the UI.

**Deeper: dotted paths.** `?expand=author.publisher` resolves `author`, then
the author's `publisher`, nested under each resolved entry's own `expanded`.
Every rule above holds at every hop, plus four that only matter below depth
one:

- **Bounded up front.** A path is at most `max_expand_depth` levels (default
  3; the setting cannot go past 5), and a request names at most
  `max_expand_paths` distinct hops (`a.b,a.c` is three). Both are a `400`
  before anything is read, as is an `expand` value longer than those caps
  could ever need — checked before it is split, so a huge query string costs
  one length check. Each hop is one batched query for the whole page
  at its level, and a row an earlier hop read is not read again — a page of
  fifty books expanding `author.publisher` is two record queries, not a
  hundred.
- **Cycles stop.** A target already on its own chain — the record being read,
  or one an outer level expanded — comes back resolved and flagged
  `cycle: true`, and is not expanded again.
- **Restricted hides the subtree.** Nothing below a `restricted` entry is read,
  and its keys are not even validated: a `400 unknown` for a key under a type
  the caller may not see would name that type's fields.
- **Budgeted.** A request that would resolve more than `max_expand_refs`
  (default 1000) references below depth one is a `400`
  (`reason: expand_budget`) naming the path that crossed it, refused before
  that level is read. Every hop runs on the request's tenant-bound session, so
  a stored reference into another tenant is `dangling` at depth three as at
  depth one.

**Reverse: referrers.**
`GET /api/records/types/{key}/records/{uuid}/referrers?page=&page_size=`
answers "what points at this record", from the reference index rather than a
scan, and each entry carries the referring field's label and its `on_delete`
so a delete dialog can say *why* a delete would be blocked. Trashed referrers
are listed and flagged `is_deleted` (the delete path itself still ignores
them), and a trashed *target* answers too for a caller holding `records.edit`
— that is the screen where "what still points at this?" decides between
restore and purge.

Three numbers come back, and each means something different:

- `total` counts every referring **record**, live, trashed, visible or not.
  One record pointing at the target from two relation fields is one referrer
  here and two `items` (the panel names the field). It is the number a
  `restrict` refusal and the delete dialog speak, and the editor's
  "Referenced by" badge is the same number from the same helper.
- `hidden` is how many of those the caller may not view, because their type
  narrows `allowed_roles` past them. Stated rather than left to subtraction —
  a panel showing two of four with no explanation reads as a bug.
- `items` is the visible rows, **paginated over the visible set alone**, so
  walking pages cannot locate the hidden ones. All three are counted and
  windowed in SQL, so a page costs the page rather than the graph.

A `restrict` refusal (`409` on a delete) speaks the same three numbers:
`detail` counts every blocker, `referrers` lists at most 50 uuids of the ones
this caller may read, `more` says how many visible blockers are not listed,
and `hidden` counts the blockers whose type narrows `allowed_roles` past them
— counted, never named, exactly as the panel does.
