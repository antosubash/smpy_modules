# News API reference

All `/api/news` routes are JSON. Writes (`POST`/`PUT`/`PATCH`/`DELETE`) need
the session's CSRF token in an `X-CSRF-Token` header — the framework's
`RequiresCsrf`, as billing uses; a write without it is a `403`. Every
signed-in page carries the token as the framework's `csrfToken` Inertia prop,
and the console's own client sends it from there. Reads need no token, so the feed block on public pages is
unaffected. The session cookie's `SameSite=Lax` alone is not enough: on a
multi-tenant host every organisation's public site is same-site with the
console. Errors normally carry `{"detail": "<message>"}`; stale article writes
add `"code": "article_conflict"` (see `expected_updated_at` below). Validation
errors use FastAPI's 422 list. Every route is bound to a tenant
first — see [Tenancy](#tenancy).

## Permissions

| Permission | Grants |
|---|---|
| `news.view` | the admin article list screen |
| `news.edit` | every write below except those also marked `news.publish`; the taxonomy, search, body and revision routes; draft visibility in listings |
| `news.publish` | publish, unpublish, schedule, approve, reject, hard delete, purge — always **in addition to** `news.edit` |

An administrator resolving to the wildcard permission counts as holding all
three.

## Reading articles — anonymous

`GET /api/news/articles` and `GET /api/news/categories` (and anything under
those two prefixes, `GET` only) are open to anonymous callers, because the
**News feed** block runs on public pages. A caller without `news.edit` sees
**published** articles only, whatever filter they send.

### `GET /api/news/articles`

| Query | Default | Meaning |
|---|---|---|
| `limit` | 20 | 1–100 |
| `offset` | 0 | |
| `category` | — | category name or slug |
| `tag` | — | tag slug or name |
| `q` | — | matches headline, slug, summary (excerpt) and tags — not the body |
| `status` | — | `draft`, `published` or `undated` (no display date). An unknown value is ignored; a non-editor asking for `draft` gets an empty list. |
| `in_feed` | `false` | only articles with `show_in_feed` on |
| `undated_first` | `false` | undated before dated (the admin list's order) |
| `trashed` | `false` | the trash instead; empty for non-editors |
| `locale` | — | one language; an unconfigured value is ignored, a blank one returns nothing |
| `translation_group` | — | one article and its translations; blank returns nothing |

Order: pinned first, then newest display date, undated last, then id. With
`undated_first` it is undated first, then newest display date, then pinned (a
tie-break only), then id. Response:

```json
{
  "items": [{
    "id": 7, "slug": "budget", "title": "Budget approved",
    "excerpt": "…", "cover_image_url": "https://…", "category": "Council",
    "tags": ["finance"], "pinned": false, "show_in_feed": true,
    "author": "A. Subash", "published_at": "2026-02-01T00:00:00Z",
    "locale": "en", "translation_group": "3f2c…", "updated_at": "…",
    "status": "published", "has_unpublished_changes": false, "scheduled_at": null,
    "url": "/news/budget", "edit_url": "/admin/news/articles/7/body"
  }],
  "total": 1,
  "counts": {"all": 1, "draft": 0, "published": 1, "undated": 0}
}
```

`excerpt` is the article's `meta_description` and `cover_image_url` its
`og_image`. `url` carries the language prefix (`/de/news/…`) for non-default
languages. `status` is `draft`, `submitted_for_review` or `published`.
`has_unpublished_changes` is only ever true for an editor. `scheduled_at` is
the draft's go-live instant in UTC, set through the schedule endpoint; it is
`null` for an unscheduled draft, a published article or a caller without
`news.edit`. It is independent of the display date (`published_at`). `counts`
is scoped by `q` and `category` but not by `status`.

Anonymous responses carry `Cache-Control: public, max-age=60`; an editor's
`private, no-store`. Both `Vary: Cookie` (plus the tenant header on a
multi-tenant host).

### `GET /api/news/categories`

`{"items": [{"category": "Council", "slug": "council", "count": 4}]}` — counts of
published articles per category (drafts included for editors), with each managed
category's stored slug (`null` for unformalised free-text categories that have
no managed row).

### `GET /api/news/articles/{id}/tags`

`["finance", "budget"]`. Same visibility rule as the listing: an unpublished
article is a 404 to a non-editor.

## Writing articles — `news.edit`

| Method & path | Body | Returns |
|---|---|---|
| `POST /articles` | `ArticleCreate` | `ArticleRead`, 201 |
| `PUT /articles/{id}` | `ArticleUpdate` (partial) | `ArticleRead` |
| `PUT /articles/{id}/tags` | `{"tags": ["a", "b"], "expected_updated_at"?}` (full replacement) | the tag names |
| `POST /articles/{id}/translations` | `ArticleTranslationCreate` | `ArticleRead`, 201 |
| `GET /articles/{id}/detail` | — | `ArticleDetail` |
| `PUT /articles/{id}/body` | `{"draft_data": {…}, "expected_updated_at"?}` | `ArticleDetail` |
| `GET /articles/{id}/revisions` | — | `RevisionRead[]`, newest first |
| `POST /articles/{id}/revisions/{rev}/restore` | `{"expected_updated_at"?}` | `ArticleDetail` |
| `POST /articles/{id}/submit` | `{"expected_updated_at"?}` | `ArticleRead` |
| `POST /articles/{id}/trash` | — | 204 |
| `POST /articles/{id}/restore` | — | `ArticleRead` |

**`ArticleCreate`** — `{"title", "slug"?, "locale"?, "category"?, "published_at"?,
"author"?}`. `title` 1–300 chars, required. `slug` matches `^[a-z0-9][a-z0-9-]*$`
(max 200); omitted, one is derived from the title and the first free variant
(`-2`, `-3`, … up to 20 tries) taken; supplied, it is used verbatim and a clash
is 409. `locale` omitted means the site default; an unconfigured one is 422.
The article starts as a `draft` in its own translation group.

**`ArticleUpdate`** — any of `title`, `slug`, `category`, `published_at`,
`pinned`, `show_in_feed`, `author`, `meta_description`, `og_image`,
`canonical_url`, `index_in_search`, `json_ld`, plus `expected_updated_at`.
Only fields sent are applied. `published_at: null` undates the article;
`title`, `slug` and `index_in_search` refuse `null`. `canonical_url` must be an
absolute `http(s)` URL; `og_image` that or a path starting with `/`; `""`
clears either. A changed `slug` records a redirect from the old one, in the
article's language. There is no `locale` field: a language is fixed.

`published_at` is a **display date**: the calendar day as sent is stored as
midnight UTC (`2026-02-01T23:00:00-06:00` records the 1st).

**`expected_updated_at`** — send the `updated_at` you loaded; if the stored
one differs the write is refused with HTTP 409 and the JSON envelope
`{"detail": "This article was changed somewhere else. Reload to get the latest version, then make your change again.", "code": "article_conflict"}`.
Use `code == "article_conflict"` to identify a stale write; other 409s, such as
`{"detail": "Slug already in use"}`, carry their own detail and no `code` field.
The comparison and write hold the same transaction's article lock.
This optional field is accepted by metadata, body, tag replacement, schedule,
publish, unpublish, submit, approve, reject and revision restore. Omitted or
null, the write goes through as before; workflow and revision restore still
accept no request body. The article edit screen sends its current form version
on every one of these writes and adopts only successful responses. Trash has
no version input and keeps its existing behaviour.

**`ArticleTranslationCreate`** — `{"locale", "slug"?, "title"?}`. Creates a
draft sibling in the same `translation_group`, copying category, author,
display date, `pinned` and `show_in_feed`. `slug` defaults to the source's own
(or the next free variant in that language); `title` to the source's headline.

**`ArticleDetail`** — `ArticleRead` plus `draft_data`, `has_published`,
`meta_description`, `og_image`, `canonical_url`, `index_in_search`, `json_ld`,
`rejection_note`, `publish_at`, `unpublish_at`.

**`PUT /body`** autosaves the block document into `draft_data` only: it cannot
change the slug, the status or the published snapshot. The server validates
every link and embed/media URL in `draft_data` (`news.content.links`), returning
**422** naming the offending block and field on failure: any prop named `href`
or ending in `Href`, every Markdown `[label](target)` link in string props, and
every `Sources` block URL cell must have no control characters and use `http`,
`https`, `mailto`, `tel` or a scheme-less relative reference; `Embed`, `Video`
and `Audio` block `url` fields are restricted to `http`, `https` or a
scheme-less relative reference. Bundle validation applies the same rules
(allowing the bundle's `asset:` sentinel).

**`RevisionRead`** — `{"id", "article_id", "title", "event", "note",
"created_at", "created_by"}`; `event` is `publish`, `unpublish`, `submit`,
`approve` or `reject`. Restoring copies the revision's body, title, summary
and image into the draft and does not publish.

**Trash** (`POST /articles/{id}/trash`, `news.edit`) is the admin list and
editor's removal action. It hides the article immediately, keeps the slug
claimed and preserves redirects. The scheduler skips trashed articles.
**Restore** leaves the status as it was (a previously published article is live
again), clears elapsed schedule times and keeps future times. **Delete for good**
on the Trash screen uses `DELETE /articles/{id}/purge` with both permissions.
The existing `DELETE /articles/{id}` remains a permanent delete for API clients;
its meaning and permissions are unchanged.

## Publishing — `news.edit` + `news.publish`

| Method & path | Body | Effect |
|---|---|---|
| `POST /articles/{id}/publish` | `{"expected_updated_at"?}` | copies `draft_data` to the published snapshot; status `published` |
| `POST /articles/{id}/unpublish` | `{"expected_updated_at"?}` | status `draft`; clears both schedule times |
| `POST /articles/{id}/approve` | `{"expected_updated_at"?}` | `submitted_for_review` → `published` in one step |
| `POST /articles/{id}/reject` | `{"note"?, "expected_updated_at"?}` (note ≤ 2000) | `submitted_for_review` → `draft`, stores the note |
| `POST /articles/{id}/schedule` | `{"publish_at"?, "unpublish_at"?, "expected_updated_at"?}` | sets/clears the times |
| `DELETE /articles/{id}` | — | 204; deletes the article outright |
| `DELETE /articles/{id}/purge` | — | 204; deletes a **trashed** article with its tags and redirects |

All but the two deletes return `ArticleRead`. Schedule fields are
three-valued: omitted leaves the time alone, an instant sets it (stored in
UTC), `null` cancels it. `publish_at` must be strictly before `unpublish_at`
(422). Scheduling changes no status; the scheduler does when the time comes.

## Categories and tags — `news.edit`

Under `/api/news/taxonomy` (deliberately not under the anonymous
`/categories` prefix, so draft counts stay private).

| Method & path | Body | Returns |
|---|---|---|
| `GET /taxonomy/categories` | — | `{"items": [CategoryRead]}` |
| `POST /taxonomy/categories` | `{"name", "slug"?}` | `CategoryRead`, 201 |
| `PUT /taxonomy/categories/{id}` | `{"name"?, "slug"?}` | `CategoryRead` |
| `POST /taxonomy/categories/reorder` | `{"ordered_ids": [3, 1, 2]}` | 204 |
| `DELETE /taxonomy/categories/{id}?reassign_to=<name>` | — | `{"reassigned": n}` |
| `GET /taxonomy/tags` | — | `{"items": [TagRead]}` |
| `POST /taxonomy/tags` | `{"name"}` | `TagRead`, 201 (find-or-create) |
| `PUT /taxonomy/tags/{id}` | `{"name"}` | `TagRead` |
| `POST /taxonomy/tags/{id}/merge` | `{"source_id"}` | `{"moved": n}`; the source tag is removed |
| `DELETE /taxonomy/tags/{id}` | — | 204; articles keep everything else |

`CategoryRead` is `{"id", "name", "slug", "position", "article_count",
"is_system"}`; `id` is 0 for the system **Uncategorised** row and for a
category that exists only as text on articles. Category names ≤ 80 chars, tag
names ≤ 60. Renaming a category rewrites the articles carrying the old name.
Deleting moves its articles to `reassign_to` (empty = Uncategorised); it
never deletes an article. `TagRead` is `{"id", "name", "slug",
"article_count"}`.

## Admin search — `news.edit`

`GET /api/news/search?q=…&per_section=5` (1–50). Empty `q` returns nothing.
The `pages` and `media` sections and their `*_more_url` are empty unless
pagebuilder is installed and the caller holds one of its permissions.

```json
{"query": "canopy",
 "articles": [{"id": 7, "title": "…", "subtitle": "Council · draft",
               "url": "/admin/news/articles/7/edit", "excerpt": "…canopy…"}],
 "pages": [], "media": [],
 "article_total": 1, "page_total": 0, "media_total": 0,
 "pages_more_url": "", "media_more_url": ""}
```

Articles match on headline, slug, category, summary, draft body and tags.
`pages`, `media` and the two `*_more_url` fields are filled only where
pagebuilder is installed.

## Admin screens (Inertia)

| Path | Permission |
|---|---|
| `GET /admin/news/` | `news.view` |
| `GET /admin/news/categories`, `/trash` | `news.edit` |
| `GET /admin/news/articles/{id}/edit`, `/body` | `news.edit` |
| `GET /admin/news/articles/{id}/preview` | `news.edit`; 404 (not 403) otherwise; `noindex`, `private, no-store` |
| `GET /admin/search` | `news.edit` |

## Public reader routes — anonymous

Mounted under `public_route_prefix` (default `/news`) for the default language,
and `/{locale}/news` for each other content language.

| Path | Serves |
|---|---|
| `GET /news/` | archive, 12 per page, `?page=` and `?q=` |
| `GET /news/category/{slug}`, `/tag/{slug}`, `/author/{slug}` | the archive narrowed; empty (not 404) for an unknown one |
| `GET /news/{slug}` | one published article; an old slug 301s to the new one |
| `GET /news/feed.xml` | RSS 2.0, newest 20 in-feed articles of that language |
| `GET /news/sitemap.xml` | one sitemap for every language (default prefix only) |
| `GET /{default}/news/{slug}` | 301 to `/news/{slug}` (multilingual sites only) |

Archives and the feed list only published articles with `show_in_feed` on. A
page past the end is 404; a search result page is `noindex,follow`. The
article page sends an `ETag`, `Cache-Control` from the settings,
`Content-Language`, and `Content-Security-Policy` when `public_csp` is set (not
on a 304), with `<title>`, description, `og:*`, `twitter:*`, canonical, `hreflang`,
`robots` and JSON-LD written into the server-rendered `<head>`.

The article and every archive variant include a `head` prop containing the exact
values written into the server HTML. `ArticleHead` and `ArchiveHead` render from
that prop with matching `data-inertia` / `head-key` values, including `og:locale`,
`og:locale:alternate`, `hreflang` and RSS feed discovery. Hydration keeps one of
each, and client-side visits replace or remove the previous page's tags (#462).
The title uses Inertia's special title handling rather than a key. Search
archives advertise no alternate languages and keep `noindex,follow`.

The module's public strings use the address's content locale when a matching
console catalogue is loaded; a regional tag such as `de-at` falls back to
`de`. Otherwise they keep the visitor's UI language (cookie, then browser
preference). This does not change the console language cookie.

## Article contract

`news.contracts.articles` is how another module (the newsletter's article picker) finds and snapshots articles: `search_articles(session, *, tenant_id, pattern, limit=20, locale=None)` and `get_article_card(session, *, tenant_id, article_id)`, both returning `ArticleCard` (`id`, `title`, `excerpt`, `image_url`, `path`, `locale`, `published_at`). Only published, not trashed articles are found. The caller names the tenant and the contract pins it itself, as a `WHERE` and a `tenant_scope` binding: naming a different tenant than the one bound raises `TenantIsolationError`, and an invalid id raises `ValueError`: `get_article_card` raises `ValueError` when `article_id` is not an `int` (a `bool` counts as not one), and returns `None` for a non-positive or out-of-range (past INTEGER, 2**31 - 1, the type of `NewsArticle.id`) id, as for an unknown, draft, trashed or other-tenant one. `path` is site-relative and locale-prefixed except for the default language, and `image_url` may be site-relative too; the caller makes both absolute (prefixing `public_base_url`) before they go into an email. Results are newest `published_at` first, undated last. `pattern` is a `LIKE` pattern with `\` as the escape character, and `limit` is 1 to 50.

## Tenancy

| Surface | Single-tenant host | Multi-tenant host, no tenant resolved |
|---|---|---|
| `/api/news/*`, `/admin/news/*`, `/admin/search` | runs in tenant `default` | **403 `tenant_required`** |
| feed, sitemap | runs in tenant `default` | 404 "Article not found" |
| article, archive pages | runs in tenant `default` | the site's 404 page, with no layout (JSON callers: "Article not found") |

## Error messages

| Status | `detail` | Where |
|---|---|---|
| 403 | `tenant_required` | any admin/API route, multi-tenant host with no tenant |
| 404 | `Article not found.` / `Article not found` | unknown, trashed, or (to non-editors) unpublished article. A browser on a public route gets the site's 404 page instead (pagebuilder's `PublicNotFound`, `no-store`); JSON only when the caller asks for it |
| 404 | `No such page` | an archive page past the end |
| 409 | `Slug already in use` | create, update, translation |
| 409 | `Could not derive a free URL from '…'. Set one explicitly.` | create without slug |
| 409 | `This article was changed somewhere else. Reload…` | stale `expected_updated_at`; `code: "article_conflict"` |
| 409 | `This article already has a {locale} translation (check the trash).` | translations |
| 409 | `Only a draft can be submitted for review.` | submit |
| 409 | `Only a submitted article can be approved.` / `…rejected.` | approve, reject |
| 409 | `Only a published article can be unpublished.` | unpublish |
| 409 | `Only a trashed article can be purged.` | purge |
| 422 | `'fr' is not a content locale. Configured: en, de.` | create, translations |
| 422 | `publish_at must be strictly before unpublish_at` | schedule |
| 422 | `An article needs a headline.` / NUL character refused | create, update |
| 409 | `Uncategorised is a system category and always exists.` | category create/rename |
| 409 | `A category named '…' already exists.` / `That address is already used by another category.` | categories |
| 422 | `The address needs at least one letter or number.` | category slug |
| 404 | `Cannot reassign to '…': no such category.` | category delete |
| 400 | `Cannot merge a tag into itself.` | tag merge |
| 409 | `A tag named '…' already exists.` | tag rename |
| 404 | `Revision not found` / `Category not found.` / `Tag not found.` | |

## Replacing the public pages

A host's Inertia resolver may replace `News/PublicArticle` and
`News/PublicIndex`. Both receive the same flat site-frame props as pagebuilder's
`/p/*` pages when pagebuilder is installed **and mounted**: `layout_header`,
`layout_footer` (Puck documents, or `null` for an empty slot), `site_nav`
(`header` / `footer` lists of `{label, href}`), and `copy` (frame strings in the
content locale). They are omitted entirely on standalone news hosts.

`PublicLayout` and `PublicLayoutProps` are exported from
`@simple-module-py/news`. Pass those props and the page's `locale` to it to keep
the site's header, nav, footer, design pack, branding and skip link around your
content. Pagebuilder's own public shell is registered through news' optional
`pagebuilder-blocks.ts` entry, which pagebuilder loads automatically; do not
import that entry on a host without pagebuilder. The shared layout palette
loads on demand rather than entering every page's initial chunk. Without a
site frame, `PublicLayout` keeps news' original branded reading column.

Frame queries bind the request's resolved tenant through
`pagebuilder.contracts.public.layout_props` (0.0.16). They do not change the
response's tenant/cache policy; article ETags include the layout and nav so
editing either invalidates a cached article. Related stories stay in the
article's content locale and exclude its slug and translation group.

The same package root exports the stock metadata components and their types:

| Export | Props / behavior |
|---|---|
| `ArticleHead`, `ArticleHeadProps` | Pass the endpoint's `head` unchanged to keep all server tags, including language and feed links. The original props remain supported: `title`, nullable `meta_description` and `og_image`; optional `canonical_url`, `og_url`, `site_name`, `twitter_handle`, `published_at`, `author`, `category`, `index_in_search` (defaults to `true`), and `json_ld`. |
| `ArchiveHead`, `ArchiveHeadProps` | `heading`, optional `query` (defaults to `''`) and `head`. Pass `head` unchanged to keep all archive metadata. Without it, retains the original title and search `noindex,follow` behavior. |
| `PublicHeadValues` | The type of the server-resolved `head` prop, shared by both components. |
| `safeJsonLd(document)` | Serializes a JSON object and escapes every `<` as `\u003c`, preventing script termination while preserving the original JSON values. `ArticleHead` already uses it. |

For example, a replacement for `News/PublicArticle` keeps its head and frame
while drawing its own reading column:

```tsx
import {
  ArticleHead, type ArticleHeadProps,
  PublicLayout, type PublicLayoutProps,
} from '@simple-module-py/news';

type Props = ArticleHeadProps & PublicLayoutProps;

export default function BrandedArticle(props: Props) {
  return (
    <>
      <ArticleHead {...props} />
      <PublicLayout {...props}>
        <article className="my-reading-column">
          <h1>{props.title}</h1>
          {/* Render the server's `data` with your host's article body here. */}
        </article>
      </PublicLayout>
    </>
  );
}
```

A replaced index can likewise render `<ArchiveHead head={head} heading={heading}
query={query} />` before `<PublicLayout {...props}>`. Keep the head outside the
layout so loading its language catalogue cannot suspend it and remove the tags.
The stock pages use these same components; replacing a page no longer requires
copying its metadata implementation. The server's HTML head remains complete.
