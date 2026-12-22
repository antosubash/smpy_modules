# News architecture

Design records (repo root): `docs/superpowers/specs/2026-08-05-news-module-release-design.md`
and `docs/superpowers/specs/2026-10-08-news-multitenancy-design.md`. This page
describes the code as it is.

## Boundaries

News depends on the framework only (`core`, `db`, `hosting`, `inertia`,
`settings`). It once stored an article as a pagebuilder page plus a sidecar
row; it now owns the whole document, and pagebuilder is an optional
neighbour reached through exactly two files:

| Seam | Used for |
|---|---|
| `integrations/pagebuilder.py` | `available()`; Pages and Media search; links into `/pagebuilder/…`; public site layout and 404 |
| `integrations/locales.py` | borrowing pagebuilder's `content_locales` / `default_content_locale` |
| `integrations/bundle/` (via `register_bundle_section`, once per registry even across lifespan restarts) | news' section of pagebuilder's content bundle (#80): capture, validate, plan, apply through `pagebuilder.contracts.bundle`, in the restore's own session and bound tenant; labels are news' own `bundle.*` catalogue keys, rendered by pagebuilder |
| `pagebuilder-blocks.ts` + `ui/components/NewsFeed.tsx` (frontend) | registering news blocks and the optional public layout renderer |

Every Python import of `pagebuilder` is deferred into a function and guarded,
so importing news (or its migrations) never imports it — `test_module.py`
checks this in a subprocess. `ModuleMeta.depends_on` lists only the
`Settings` module.

## Data

| Table | Key | Holds |
|---|---|---|
| `news_articles` | `id`; unique `(tenant_id, locale, slug)`; unique `(tenant_id, translation_group, locale)` | headline, slug, `locale`, `translation_group`, `draft_data`, `published_data`, `status`, SEO (`meta_description`, `og_image`, `canonical_url`, `index_in_search`, `json_ld`), `rejection_note`, `deleted_at`, `category`, `pinned`, `show_in_feed`, `author`, `published_at`, `publish_at`, `unpublish_at` |
| `news_article_revisions` | `id`, FK `article_id` | one row per status transition: `event`, `note`, title, summary, image, `data` |
| `news_article_redirects` | unique `(tenant_id, locale, from_slug)`, FK `article_id` | old slugs that 301 to the current one |
| `news_categories` | unique `(tenant_id, name)`, `(tenant_id, slug)` | display order (`position`) and URL slug for a category *name* |
| `news_tags` / `news_article_tags` | unique name/slug per tenant; composite PK | tags and their links |

Every table uses `MultiTenantMixin`. Notable choices:

- **`category` is a string on the article**, not a foreign key.
  `news_categories` only adds ordering and a slug to a name articles already
  carry, so renaming a category is a bulk update, deleting one reassigns its
  articles, and a category typed but never formalised still lists.
- **`author` is free text**, not a user reference: a byline outlives the
  account. Author archives are resolved by slugging stored bylines
  (`authors.py`); there is no author table.
- **`translation_group`** is a generated uuid hex, not a pointer to an
  "original": translations are siblings, so deleting one orphans none.
- **`locale` is fixed** for an article's lifetime; there is no update path for
  it, because slugs and redirects are scoped per locale.

## Draft and published

`draft_data` is what the canvas edits and autosaves. `publish`/`approve` copy
it into `published_data`, the only body the public viewer serves.
`unpublish` keeps `published_data` (the last thing readers saw). An article
is *live* when `status = published` and `published_data` is not null;
`has_unpublished_changes` is live and `draft_data != published_data`,
compared rather than inferred from a timestamp. The preview renders
`draft_data` through the same `PublicArticle` screen as the viewer
(`endpoints/public/_render.py`).

Concurrent edits: every write carrying `expected_updated_at` is refused with
409 if it differs (`content/_fresh.ensure_fresh`), and status transitions use
a compare-and-set on the status (`claim_status`) so two reviewers cannot both
approve.

## Workflow (`content/_workflow.py`)

| Action | From | To | Revision | Also |
|---|---|---|---|---|
| `submit_for_review` | `draft` | `submitted_for_review` | `submit` | — |
| `approve` | `submitted_for_review` | `published` | `approve` | snapshot; clears `publish_at` and an elapsed `unpublish_at` |
| `reject` | `submitted_for_review` | `draft` | `reject` (note) | sets `rejection_note`; clears `publish_at` |
| `publish` | any | `published` | `publish` | snapshot; no-op if already live, identical and nothing scheduled |
| `unpublish` | `published` | `draft` | `unpublish` | clears both schedule times |
| `trash` / `restore` | — | unchanged | none | `deleted_at`; restore clears elapsed schedule times |
| `purge` | trashed only (endpoint) | deleted | — | removes redirects, revisions, tag links |

`rejection_note` is cleared on every other transition. Revisions are the
audit log; `restore_revision` copies one back into the draft and never
publishes. `NOT_TRASHED` (`deleted_at IS NULL`) is applied by every read
except the trash listing.

## Permissions and visibility

`news.publish` is separate from `news.edit` so a host can enforce review;
every publish-class route requires both. Listing reads are registered as
anonymous public routes (`PUBLIC_READ_PREFIXES`, GET only), and
`endpoints/api/_deps.may_see_drafts` is the single rule for whether a caller
sees drafts — it reads the resolved permission set (wildcard or `news.edit`).
The taxonomy and search routes sit under `/taxonomy` and `/search` precisely
so they are *not* under the anonymous prefixes.

## Scheduling (`scheduler.py`, `content/_claims.py`)

The loop runs per process. Each tick reads the distinct tenants with due
work under `all_tenants()`, then per tenant opens a session under
`tenant_context` and calls `ArticlesService.process_due(now)`, always
committing. `process_due` first retires missed windows (both times past →
both cleared, still a draft), then for each candidate **claims** it with one
conditional `UPDATE … SET publish_at = NULL WHERE id = :id AND status = …
AND publish_at <= :now` and acts only if a row was updated. Row claims work
on SQLite and Postgres alike and need no lease table; a crash mid-flip rolls
the claim back. A failed flip releases the claim and logs a warning.

## Tenancy (`tenancy.py`)

`configure(app)` (in `on_startup`) detects `SINGLE` or `MULTI` from the built
middleware stack and refuses a fixed default tenant other than `"default"`.
Router dependencies bind the tenant before `get_db`, so the commit happens
while it is bound:

- `bind_admin` — every API and admin view router. SINGLE → `default`; MULTI →
  the resolved tenant, else **403 `tenant_required`**.
- `bind_public` — the feed and sitemap. SINGLE → `default`; MULTI → the
  resolved tenant, else 404 with the same message as an unknown slug.
- `bind_public_viewer` — the article, archive and default-locale alias routes.
  The same rule, but with no tenant it yields `None` and the endpoint answers
  with the site's 404 without a lookup, rendered with no layout (#248).

**The site's 404.** Every reader page that has nothing to show (unknown,
draft, in review, trashed or not-yet-live article; an archive page past the
end; no tenant) answers through `endpoints/public/_not_found.py`. Where
pagebuilder is mounted that is its `PageBuilder/PublicNotFound` page, reached
only through `pagebuilder.contracts.public.render_not_found`: the tenant's
header, footer, branding and design pack, in the address's language,
`Cache-Control: no-store`, `Vary` on the tenant. Old-slug redirects are
checked first and still win. Without pagebuilder (or with one older than
0.0.13) it is the host's error page, still `no-store`. A JSON caller gets
`{"detail": "Article not found"}` (or `"No such page"` past an archive's end).
- `search_tenant()` — cross-module reads of pagebuilder's tables pin
  `tenant_id` explicitly: the tenant `bind_admin` bound, else **403
  `tenant_required`** — never a fallback to `default` (#210).

Public responses add `Vary: Cookie` (plus the tenant header) in MULTI mode
via `vary_on_tenant`, since the same URL can serve different tenants.

**The guard (#335).** `on_startup` installs the fail-closed ORM guard records,
images and newsletter use (the framework's `ModuleTenancy.install_guard`): an ORM
statement or flush on a news table with no tenant bound raises `TenantUnbound`
instead of reading every tenant's rows. The scheduler's tenant scan is the one
deliberate cross-tenant read, tagged `tenancy.all_tenants(stmt)`;
`news.contracts.articles` binds the tenant its caller names (`tenant_scope`).
Core statements over `__table__` and `text()` are invisible to it.

## Public surface (`endpoints/public/`)

`boot.mount_public_routers` mounts one router per content locale at
`{locale prefix}{public_route_prefix}`; `boot.exempt_public_routes` exempts
each from auth (prefix with trailing slash, plus the bare path exactly).
Inside one router, fixed paths (`feed.xml`, `sitemap.xml`, `/`,
`/category/…`, `/tag/…`, `/author/…`) are registered before the `/{slug}`
catch-all — the order is load-bearing. The sitemap hangs off the default
locale only and lists every language. `_head_pages.py` builds title, meta, OG,
Twitter, canonical, `hreflang`, `robots` and JSON-LD markup; `_head.py` supplies
escaping and injects it into the server-rendered shell. `_lang.py` rewrites
`<html lang>`, because the host has no SSR.
Each endpoint resolves one `head` prop for both server markup and
`ArticleHead` / `ArchiveHead` (host replacements should pass `head` unchanged).
Every meta tag, canonical, `hreflang` alternate, RSS feed link and JSON-LD script
has a matching Inertia key; the title uses Inertia's special title handling.
Hydration keeps those values, and client visits replace or remove every tag as
the current page requires (#462). `og:locale:alternate` names other published
languages, excluding the current language and `x-default`. The head stays outside
the optional site-layout language boundary so loading a catalogue cannot remove it.
Before Inertia resolves its shared props,
`use_content_locale` overrides the request's reader locale with the content
locale's available catalogue (exact tag, then primary subtag), so news' public
strings agree with the address and pagebuilder's frame. If neither catalogue
is loaded, the reader's locale stays in place.
The article body itself is rendered client-side.

## Settings

`NewsSettings` keeps only init kwargs as a source (no env, `.env` or
secrets) and is registered with `register_module_settings` under the package
`news`. Boot-time fields (`public_route_prefix`, `scheduler_enabled`,
`scheduler_interval_seconds`) carry `requires_restart` and are read from
`app.state.news.settings` in `on_startup`, after hydration. Per-request code
reads the process-global `settings.active()`, republished on
`SettingsReloaded`. Content languages live in `news.core.locales`, published once
at startup from pagebuilder's hydrated settings or falling back to `en`.

## Console i18n

Strings live in `news/locales/en.json` under the `news` namespace
(`locale_dirs()`). The frontend derives its key tree from that JSON
(`utils/i18n.ts`) so `tsc` rejects an unknown key. Puck block labels hold
keys resolved at render (`components/body/localizeConfig.ts`); the feed
block's are resolved by pagebuilder's own `localizeConfig`, hence the
`>=0.0.8` floor on the extra.

## File map

| File | Responsibility |
|---|---|
| `module.py`, `boot.py` | framework hooks; startup mounting and auth exemptions |
| `settings.py`, `locales.py` | DB-backed settings, URL builders; content languages |
| `tenancy.py` | mode detection and tenant binding |
| `models/` | tables |
| `content/` | `ArticlesService`: create/update, slugs, workflow, trash, revisions, claims |
| `service.py`, `query_filters.py`, `card.py`, `counts.py` | listing reads and the `ArticleRead` shape |
| `category_service.py`, `tag_service.py`, `authors.py`, `redirects.py` | taxonomy, bylines, old slugs |
| `search_service.py` | admin search |
| `scheduler.py` | the polling loop |
| `integrations/` | the only pagebuilder seam; `integrations/bundle/` is news' content-bundle section (#80) |
| `endpoints/api/`, `endpoints/views.py`, `endpoints/public/` | JSON API, admin screens, reader routes |
| `pages/`, `components/`, `hooks/`, `utils/` | React screens (only real Inertia pages under `pages/`) |
| `pagebuilder-blocks.ts` | News feed block registration (needs pagebuilder; loaded only by pagebuilder's `puck-blocks.ts`) |
