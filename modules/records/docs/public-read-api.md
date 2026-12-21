# Records: public read API

Off by default and per type. Setting `is_public` on a Record Type serves its
published records anonymously at three routes, under `public_route_prefix`
(default `/api/records/public`):

| route | answers |
|---|---|
| `GET`/`HEAD` `{prefix}/{type_key}` | `{items, total, total_capped, page, page_size, next_cursor, media_url_template}` |
| `GET`/`HEAD` `{prefix}/{type_key}/stats` | `{value}` — `metric=count` (the listing's `total`) or `sum:<public number field>`, for the `RecordStats` block; see [docs/api-reference.md](api-reference.md#live-counts--type_keystats) |
| `GET`/`HEAD` `{prefix}/{type_key}/{uuid}` | one record |

A record reads back as `uuid`, `slug`, `locale`, `translations`,
`display_title`, `published_at` and `data` — nothing else. The audit columns, `version`, `status`, `invalid`,
`invalid_since` and
the reserved `_orphaned` sub-key (a deleted field's retained values, which are
the admin's undo buffer) are removed from the *shape*, not filtered out of the
query. The public filter grammar does not answer about `invalid` either:
whether a published record is behind its schema is the admin's problem.

The rules worth knowing before you point a site at it:

- **A type that is not public is a `404`, identical to one that does not
  exist**, by key and by uuid alike. A draft, a trashed record and an unknown
  uuid answer with that same body, so nothing here can be used to enumerate
  what an install holds.
- **The filter and sort grammar is the admin one, over indexed fields and the
  public shape's own columns only.** Indexed declared fields, plus `slug`,
  `display_title` and `published_at`. `status`, `position`, `created_at` and
  `updated_at` are removed from the shape and therefore from the grammar —
  otherwise an anonymous caller could binary-search an audit timestamp it
  cannot read. A filter or sort naming one of those, or a field that is
  unindexed, non-existent or mid-reindex, is the same `400` naming the field —
  never the admin API's `409`: "cannot" and "cannot right now" are the same
  answer to a caller who has no business seeing operational state.
- **`?locale=` names the language the listing is of, and its absence means
  `default_content_locale` — never "all".** An anonymous reader is asking for
  one site, and merging languages into one list is how a German record ends up
  rendered on an English page. A locale that is not configured is a `400`
  naming it and listing the ones that are; that is the site's own front door,
  not an oracle over private content. The by-uuid route is **locale-blind** and
  ignores `?locale=`: a uuid names exactly one record, in exactly one language.
  `translations` lists that record's **published, live** siblings — `locale`,
  `uuid` and `slug` each — so a site can render a language switcher without
  advertising an address that answers `404`. It is resolved in one batched
  query per page, never one per row.
- **No `?expand=`** — an anonymous caller must not be able to turn one request
  into a batch of joins against other types, some of which may not be public.
  `expand` and `trashed` are simply not parameters here; unknown ones are
  ignored.
- `page_size` is clamped to `max_page_size` rather than refused.
- **`media_url_template`** is how a site shows a `media` value: a URL with
  `{id}` in it, when the host's media library lets anonymous visitors download
  files — and `null` otherwise, which with `file_storage` is always. A `media`
  value itself is the file's id; `null` means there is no address a visitor
  could load it from.
- **`?after=`, `?total=false` and the `max_count` bound apply here too** — see
  [Paging a large type](working-with-records.md#paging-a-large-type). A client walking a large public
  type is precisely the caller that should not be paying for an `OFFSET` and a
  count it never reads.
- **Both reads are cacheable.** They carry a weak `ETag` over the content they
  are about to return and `Cache-Control: public, max-age=N`, where `N` is the
  `public_cache_seconds` setting (60 by default). A conditional GET whose
  `If-None-Match` matches is a `304` with no body. Set it to `0` for
  `Cache-Control: no-store` and no validator, on an install whose "published"
  means "visible the instant it is saved". On a multi-tenant host both also
  carry `Vary: <tenant header>`, and a signed-in reader's answer is `private`;
  every public *error* there (`404`, `400`, `422`, `500`) carries the same
  `Vary` and `Cache-Control: no-store`, since one URL can be a `200` for one
  tenant and a `404` for another.

  > A *shared* cache still cannot store these on a stock host: every anonymous
  > response also carries `Vary: Cookie` and a fresh `Set-Cookie: session=…`,
  > written on every request by the framework's `InertiaLayoutDataMiddleware`
  > (`simple_module_hosting/_inertia_shared.py:54`). This module writes nothing
  > to the session and does not work around it; until that is fixed upstream,
  > the headers help a browser and a private cache rather than a CDN.
