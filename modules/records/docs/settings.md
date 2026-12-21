# Records: settings

DB-backed via the framework's settings module — no `SM_RECORDS_*` environment
variables are read. Configure on the Settings screen or with
`scripts/set_setting.py`.

| setting | default | restart? |
|---|---|---|
| `public_route_prefix` | `/api/records/public` | yes |
| `content_locales` | `["en"]` | yes |
| `default_content_locale` | `en` | yes |
| `media_api_prefix` | `null` (detect) | yes |
| `default_page_size` | 25 | no |
| `max_page_size` | 200 | no |
| `revision_limit` | 50 per record | no |
| `max_payload_bytes` | 262144 (256 KB) | no |
| `max_count` | 10000 | no |
| `max_filter_terms` | 20 | no |
| `max_sort_terms` | 5 | no |
| `max_in_values` | 200 | no |
| `max_expand_depth` | 3 (at most 5) | no |
| `max_expand_paths` | 50 | no |
| `max_expand_refs` | 1000 | no |
| `preview_sync_limit` | 5000 | no |
| `preview_job_ttl_seconds` | 600 (10 min) | no |
| `max_import_bytes` | 52428800 (50 MB) | no |
| `max_import_rows` | 20000 | no |
| `max_bulk_records` | 500 | no |
| `public_cache_seconds` | 60 | no |
| `max_fields_per_type` | 100 | no |
| `max_indexed_fields_per_type` | 25 | no |
| `reindex_batch_size` | 500 | no |
| `reindex_stale_after_seconds` | 900 (15 min) | no |
| `menu_refresh_seconds` | 5 | no |
| `public_submissions_enabled` | `true` (nothing is accepted until a type opts in) | no |
| `public_submissions_rate_per_ip` / `_type_rate` | `5/10minute` / `60/hour` | no |
| `public_submissions_confirm_rate_per_email` | `3/day` | no |
| `public_submissions_min_fill_seconds` / `_token_max_age_seconds` | 3 / 7200 | no |
| `public_submissions_confirm_ttl_hours` | 168 | no |
| `public_submissions_max_links` / `_max_body_bytes` | 5 / 16384 | no |
| `public_submissions_allowed_origins` | `[]` | no |
| `public_submissions_store_ip_hash` / `_store_user_agent` | `true` / `true` | no |
| `public_submissions_captcha_provider` / `_site_key` / `_secret` | `none` / `""` / `""` | no |
| `public_submissions_retention_enabled` / `_retention_interval_seconds` | `true` / 3600 | no |
| `public_submissions_delivery_retention_days` | 30 | no |

`content_locales` and `default_content_locale` are the languages records may
be authored in — see [Content languages](content-languages.md).

`media_api_prefix` is where the `media` field picker finds the media library
— see [Media fields](working-with-records.md#media-fields). `null` detects `file_storage` at startup,
`""` turns the picker off, and a path such as `"/api/file-storage"` uses that
one; it is edited as JSON because of those three states, and must be a path on
this host.

`menu_refresh_seconds` is the refresh window of the sidebar and of the role
editor's per-type permissions. See [Sidebar entries](working-with-records.md#sidebar-entries) and
[Permissions](permissions.md).

The `public_submissions_*` settings are one deployment's limits for website
forms and newsletters, shared by every type and tenant — see
[Public forms and newsletters](website-forms.md). What one form
accepts lives on its type.

`max_count` is how far a list page's `total` is counted exactly — see
[Paging a large type](working-with-records.md#paging-a-large-type). `max_bulk_records` is how many
records one bulk request may name — see
[Acting on many records at once](working-with-records.md#acting-on-many-records-at-once). `preview_sync_limit` is the
largest type a schema preview will dry-run inside the request, and
`preview_job_ttl_seconds` is how long a finished preview's report stays
reusable by the save that follows it — see
[Changing a schema that already holds records](schema-changes.md).

`public_route_prefix` is one of the four settings above a change to needs a
restart, and the only one whose reason is about routes it mounts. The routes it
configures are mounted — and exempted from authentication — while
the app boots, because the prefix only exists as the operator set it once the
host has hydrated these settings from the database.

It is validated on save: it must start with `/`, must name at least one path
segment, and may not be `/api`, `/admin`, `/api/records`, `/admin/records` or
a parent of any of them. The exemption it registers disables `AuthMiddleware`
for every `GET`/`HEAD` under it — host-wide, not just for this module — so a
parent path would hand the admin surface to anonymous callers and an empty
value would hand them the whole site. A value *under* the admin API's prefix
is harmless; the exemption cannot reach upwards. A stored value that predates
this rule is logged as an error at boot and replaced by the default rather
than failing the lifespan: the only screen that could fix it lives in the app
that would not start.
