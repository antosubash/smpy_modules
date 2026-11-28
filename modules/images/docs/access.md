# Access and originals

One policy object answers every question about a collection, and an image is
visible exactly when its collection is. Lists, counts, tiles, renditions,
groups, the review queue and the contracts all go through it in SQL, so a
caller never sees a count or a row they cannot open.

## Visibility

| Level | Who can view |
| --- | --- |
| `private` | The owner, users with a share, and `images.manage` |
| `internal` | Any signed-in member of the tenant, read-only |
| `public` | Anyone, anonymously, at `/images/c/{slug}` and the `/api/images/public/` routes |

`internal` is what the portal calls "public" (any logged-in user). A multi-tenant
request resolves a tenant only for an active member, and on a single-tenant host
every user is one, so "member of the tenant" is decided by the tenant binding
and not by an extra check. A private or internal collection is the 404 an unknown
slug gets on the public routes, whoever asks, the owner included.

Making a collection `internal` or `public` needs `images.publish` (or
`images.manage`) as well as being its owner.

## Who may do what

The framework's `sharing` module offers two share roles, `view` and `edit`, and
images grants nothing else through a share (a future role cannot widen it).

| Action | View | Edit share | Owner or `images.manage` |
| --- | --- | --- | --- |
| Open the collection, gallery, groups, map, prompts | yes | yes | yes |
| Rename, change the description | | yes | yes |
| Upload, import, edit an image's metadata | | yes | yes |
| Create and edit groups, assign images | | yes | yes |
| Create and edit prompts; review results | | yes | yes |
| Run a prompt on named images (`missing` or `stale`) | | yes | yes |
| Re-process one image (not `force`) | | yes | yes |
| See pipeline progress and step outputs | | yes | yes |
| Run a prompt over the whole collection, run with `all`, switch `auto_run` on | | | yes |
| Edit the pipeline, restart it, apply a preset, `force` a re-run | | | yes |
| Delete images or the collection | | | yes |
| Change visibility, manage shares | | | yes |

The portal's four roles (view, contribute, manage, own) collapse to this on
purpose: contribute and manage are both an `edit` share here, with the
destructive and cost-bearing actions kept for the owner. A portal user who needs
"manage" as a share needs a roles extension in `sharing`, not a table here.

## Sharing

Images builds its own share dialog on `/api/sharing/shares`, and a user picker,
`GET /api/images/collections/{id}/share-candidates?q=`. The picker is for the
owner and `images.manage`, uses the host's user directory (503
`user_directory_unavailable` without one), skips inactive users and the owner,
and on a multi-tenant host lists only members of the bound tenant.

**It never lists the directory (#357).** A `q` shorter than three characters
after trimming, empty included, answers `[]` without searching, and the share
dialog asks for three before it sends anything. The route also has its own rate,
60 requests a minute per signed-in user, above what steady typing through the
dialog's 250 ms debounce sends (the framework's rate-limit middleware, registered
in `ImagesModule.register_rate_limits`; `429` with `Retry-After` beyond it). On a single-tenant host, where there is no membership to filter
by, these two are what keep a user who may create a collection from paging
through every account's name and address.

**It is not an email oracle (#407).** Matches are filtered before the limit: a
user is returned only when `q` (trimmed, case- and NFC-folded) matches part of
their display name or equals their full email address — partial email substrings
never match, and users whose display label itself carries an address (`@`) are
matched only by their full address. Returned email addresses (and labels
carrying one) are masked as `a***@domain` unless `q` equals the user's exact
full email address.

**Purging a collection removes its share rows.** When the janitor deletes a
whole collection it also calls the framework's
`sharing.contracts.forget_resource` for it (`images.collection`, the id's
canonical hex form), in the same session and under the tenant it bound, so the
rows go in the purge's transaction or not at all. Shares of other collections,
another tenant's rows and other resource types are untouched. Trashing alone
keeps the shares: a restored collection is shared as before.

## Originals and display copies

When an image has a display copy (a step such as `anonymize` wrote one), every
viewer, gallery, rendition and public route serves the display copy. The
original is served by `GET /api/images/images/{id}/original` only to **the owner
and holders of `images.originals.view`**. `images.manage` alone does not open
it, and an edit share does not either. A refused request is a 403.

The public twin answers as the anonymous surface for everyone, so a protected
original is a 403 there even for its owner.

Public image byte routes (`/api/images/public/c/{slug}/images/{id}/r/{size}`,
`…/display`, `…/original`) carry their own per-IP rate limit (600/minute,
`GET`/`HEAD`) so loading a gallery page of thumbnails does not exhaust the
host's `rate_limit_public` budget. Collection pages and JSON APIs keep the host
rate.

### Withheld images

A display mutator (the `anonymize` step, or a plugin's) must have finished
before the original or any rendition cut earlier can be trusted. Until it has,
the image is **withheld**: no display copy, no renditions, and the original is
protected. This is decided from stored state, never from the live registry
alone, so it fails closed:

- A withheld image is a **404 for everyone who may not edit the collection**,
  with the same body and negotiation (JSON, HTML or Inertia) as an id that does
  not exist, so the two cannot be told apart. Editors see it, marked as pending.
  That holds for writes too: a viewer's `PATCH`/`DELETE` of a withheld image or
  of a group whose images are all withheld (and `POST …/reprocess`) is that 404,
  not the 403 an image they can see gets.
- A viewer's counts, bounding box, gallery, groups, map points and PMTiles cover
  only display-safe images. An editor sees the raw numbers.
- A viewer's prompt-result list leaves out **group-level** results, because a
  group summary describes members that may be withheld.
- A viewer sees a step's name, status and error code but not its output or
  message. The pipeline overview is an editor's, so viewers have no progress
  read-out.
- A non-editor holding `images.originals.view` cannot read a withheld original;
  they can read it once processing has finished.

Uninstalling a plugin that provided the display mutator leaves the collection's
`protect_originals` set, so its displays are **withheld until the owner re-saves
the pipeline** without the missing step (a save with a display mutator beside an
uninstalled step is refused). This costs availability and is deliberate.
When a step publishes a new display copy, the runs of every other display
mutator, and of every uninstalled step that might be one, go back to pending, so
those results are lost until they are re-run.

## The public surface

Public routes are `GET` and `HEAD` only: the collection page, the gallery
(`/api/images/public/c/{slug}/images`), points, `map.pmtiles`, and the
`r/{size}`, `display` and `original` byte routes. An unknown slug, a foreign
tenant and an unbound tenant all get the one 404 body.

`/api/images/public/stats?metric=…&collection={slug}` answers one number,
for the pagebuilder `ImageStats` block. `images` and `located`
count exactly what the gallery lists (not trashed, past the redaction gate, with
a current `small` rendition; `located` also needs both coordinates in
range, the map's rule), for one public collection or summed over every
public collection when `collection` is left out. `collections` counts the public
collections. It never reads the stored `image_count`, which includes images the
public must not see. For `images` and `located` a private, internal, trashed or unknown slug is the
same 404; `collections` ignores `collection` (the block sends none), so it
answers 200 whatever the slug. An unknown or missing `metric` is a 400.

The answer is `{"value": n, "capped": bool}` and every count is bounded, since
the route is anonymous: a count reads at most `MAX_COUNT + 1` (10,000) rows and
past that answers `{"value": 10000, "capped": true}`, which the block shows as
`10,000+`. The total over every public collection is one count, however many
collections it spans: the collections are grouped by redaction gate
(`redaction.gate_key`, decided in Python against the installed steps) and the
statement holds each group to its own gate. Deciding the gates reads the
collections, so at most `MAX_COLLECTIONS` (200) public ones are considered;
past that the total is `{"value": null, "capped": true}` (the block shows a
dash) rather than a partial sum. A named collection always answers.

Every byte response can be revoked later (the collection goes private,
`protect_originals` is switched on, anonymization is enabled, a share is
withdrawn), so **every response revalidates**: nothing is `immutable` or carries
a `max-age`. Each one has a strong `ETag`, a cache must send `If-None-Match`
before reusing it, and the 304 is answered only after the full access and
redaction check, so a revoked image stops being served from caches too. The
cost is one small round trip (a 304) per reuse. `?v=` in a URL still names the
bytes, so a regenerated rendition or display copy gets a new URL.

Who may share the answer:

- `public, no-cache` only for a rendition or display copy of a public
  collection through the anonymous twin, when the request's tenant was not
  picked by anything request-specific (a multi-tenant host never qualifies).
- Everything else is `private, no-cache`.
- A protected original is `private, no-store` for everyone, the owner included.
- The map surfaces (points, `map.pmtiles`) follow the same split; the points
  ETag digests the answer itself, so a gated page never validates a raw one.
- The counts follow the same split, `public, no-cache` when shareable and
  `private, no-cache` otherwise, with no ETag. They revalidate like everything
  else rather than carrying a `max-age`: the fallback tenant's answer has no
  `Vary` that a request choosing another tenant would miss, so a fresh shared
  copy could reach that request. Each count is bounded, so this is affordable.
- Error answers on the public routes carry `no-store`.

`public_asset_base_url`, when set, makes public pages link renditions of public
collections to that origin (a bucket or CDN) instead of this application. It is
single-tenant only: on a multi-tenant host the public routes learn the tenant
from the request's organisation subdomain, which one CDN origin cannot carry,
so the setting is ignored there and a warning is logged at boot.

## Tenancy

Every router binds a tenant through `sm_images.core.tenancy`, a copy of records':
a single-tenant host uses `default`; a multi-tenant host uses the tenant the
framework resolved (`request.state.tenant_id`); none resolved is a 403
`tenant_required` for the console and API and a 404 for public routes. A tenant
resolved upstream always wins. Beat and recovery tasks enumerate tenants and
work under `tenant_context` for each.

## Background work runs under the starter's right

An import or regroup runs for hours. The right it was accepted under (owner, an
edit share, or `images.manage`) is recorded on the job and re-checked by the
worker when a runner starts, before each chunk and before each download batch.
When the right is gone the job is cancelled with `access_revoked`.

A whole-collection pipeline restart and a queued whole-collection prompt run
(either needs the owner or `images.manage`; a share never suffices) record who
started them in the same way. The runner re-checks that right when it starts
and before each chunk (1000 images for a restart, 500 for a prompt run); once
it is gone the run stops where it is, so a manager who has left the tenant does
not keep spending its AI quota. A stopped restart is marked finished and is not
resumed by `images.reconcile`.

For a job started under `images.manage`, the worker does not re-resolve the
permission: it checks that the user still exists, is active and (multi-tenant)
is still a member. A manager who loses `images.manage` but keeps membership
therefore finishes a job already running.
