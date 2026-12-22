# Changelog

One version covers every package in this repo (releases are lockstep). Entries
name the module they affect.

## 0.0.21 (unreleased)

### Added

- **webhooks: new `simple_module_webhooks` module for outbound webhooks** (#402).
  Adds tenant-scoped outbound webhook endpoints (`webhooks_endpoint`) and durable
  delivery logs (`webhooks_delivery`) with `enc:v2:` sealed signing secrets,
  dual-secret rotation grace windows, HMAC-SHA256 `X-Webhook-Signature` headers,
  SSRF-guarded IP-pinned delivery (HTTPS-only by default, no redirects, 10 s
  timeout), exponential-backoff retries (1 m / 5 m / 30 m / 2 h / 8 h),
  circuit-breaker auto-disable, daily retention pruning, cross-module contracts
  (`sm_webhooks.contracts`: `register_event`, `emit_event`, `emit_event_in_worker`),
  and an English/German admin console at `/admin/webhooks`.
- **webhooks, records, events, images: domain events as webhooks.**
  `sm_webhooks.contracts.forward_event` sends a bus event as a webhook, and the
  webhooks module subscribes to every declared one. Records offers 7 events,
  events 9 and images 4, each behind a new optional `webhooks` extra
  (`simple_module_webhooks>=0.0.21,<0.1`). Events' and `images.processed` are
  queued from the outbox; the rest are best effort after the commit. Bodies carry
  identifiers and states, never content or the tenant id. The endpoint form no
  longer ticks the first event for a new endpoint.

### Changed

- **Every module's tenancy and stored-secret crypto now come from the framework**
  (`ModuleTenancy`, `SealedSecrets`; needs framework 0.0.55), replacing twelve tenancy and
  seven crypto copies. Stored `enc:v1:` and `enc:v2:` values open unchanged. Behaviour
  changes: `SM_PREVIOUS_SECRET_KEYS` is honoured beside `SM_SECRET_KEY_PREVIOUS`; records
  and images refuse the reserved tenant id `platform`, like the other modules; news and
  pagebuilder raise instead of silently replacing a different bound tenant; webhooks no
  longer reports single-tenant mode on a multi-tenant host before startup. The private
  modules `core/tenancy/_mode.py`, `_guard.py`, `_scope.py` and `_configure.py` are gone.
- **ai, chat: long-running job completion and failure notifications** (#573).
  `simple_module_ai` adds an optional `notifications` Python extra
  (`simple_module_notifications>=0.0.21,<0.1`) and registers two notification
  kinds at import time (`ai.job_finished` and `ai.job_failed`) with English and
  German preference labels and localized message copy. Both `run_agent()` and
  `stream_agent()` accept optional `notify_after_seconds` (default `30.0`,
  negative values opt out) and `notify_link` parameters, notifying the
  initiating user on completion, HITL approval pause (with distinct per-approval
  deduplication keys), or execution-phase non-cancelled failure with safe
  error-code-mapped messages, bounded dispatch timeouts, digest-preserved
  deduplication keys, and `check_link`-validated relative deep links. `AgentDefinition.thread_url` lets
  consumer agents supply thread links automatically, and `simple_module_chat`
  (raising its floor to `simple_module_ai>=0.0.21,<0.1`) wires `/chat/?thread={id}`.
  Notifications skip DB work when `simple_module_notifications` is uninstalled,
  unmounted, or disabled in worker settings, and degrade cleanly on registration
  or runtime errors.
- **images: processing completion and failure notifications** (#573).
  `simple_module_images` adds an optional `notifications` Python extra
  (`simple_module_notifications>=0.0.21,<0.1`) and registers two notification
  kinds at import time (`images.processing_finished` and
  `images.processing_failed`) with English and German preference labels and
  localized message copy. When all images in a collection settle (and no active
  import remains), a post-commit check in an isolated session notifies the
  collection owner with processed/failed counts (ignoring historical failures
  from disabled steps) and a completion fingerprint. Terminal
  import jobs (completed, failed, and ZIP upload failures) and regroup jobs
  (distinguishing `dry_run` previews from applied regroups) notify the current
  run's actor (`run_as`, falling back to collection owner) fenced on generation
  and terminal status, and re-evaluate settled collection processing when the
  last active import finishes or cancels. All hooks link to
  `/admin/images/{collection_id}`, clamp title/body/dedupe keys, skip DB work
  when `simple_module_notifications` is uninstalled or unmounted, and degrade
  cleanly on runtime errors.
- **billing: payment failure and subscription ending notifications** (#573).
  `simple_module_billing` adds an optional `notifications` Python extra
  (`simple_module_notifications>=0.0.21,<0.1`) and registers two notification
  kinds at import time (`billing.payment_failed` and
  `billing.subscription_ending`, both non-digestible) with English and German
  preference labels and localized message copy. Transitioning a subscription
  into `past_due` or `unpaid` (excluding `paused`), scheduling cancellation at
  period end (including rescheduling the ending date), or transitioning into
  `canceled` (excluding abandoned `incomplete_expired` checkouts) notifies
  eligible recipients: active/enabled local organisation owners and external
  owner IDs without local user rows in multi-tenant mode (linking to
  `/billing/`), active/enabled `Admin`-role holders as the single-tenant
  fallback when no eligible `default` owner remains (linking to
  `/admin/billing/subscriptions`), or the active/enabled subscribed user under the
  single-tenant scope in user mode (linking to `/billing/`). Notifications run
  in bounded 500-recipient batches inside protective savepoints with isolated
  error handling, deduplicate across webhook retries and reconcile passes, and
  degrade cleanly to a no-op when `simple_module_notifications` is uninstalled
  or unmounted.
- **records: assigned-record update notifications** (#573).
  `simple_module_records` adds an optional `notifications` Python extra
  (`simple_module_notifications>=0.0.21,<0.1`) and registers the
  `records.assigned_changed` notification kind at import time with English and
  German labels and localized message copy. Updating a record (including status
  changes, bulk updates, revision restores, host-configured import updates
  including CLI `--app` imports, and `on_delete=set_null` referrer rewrites,
  while suppressing internal public submission bookkeeping and using opaque
  record UUIDs in public-submission notification titles) notifies assigned
  users resolved from `assignee_id`, `assigned_to`, or `owner_id` in
  `record.data` (or `record.created_by` when none are set), skipping
  self-updates (UUID-normalized). Recipients are checked fail-closed against
  the configured user directory, tenant membership, `records.view`, and the
  type's `allowed_roles`, delivered in bounded 500-recipient batches inside
  protective savepoints, deduplicated per
  `(type, record_uuid, incarnation, version)`, and degrade cleanly to a no-op
  when `simple_module_notifications` is uninstalled, unmounted, or unavailable.
- **newsletter: campaign completion and failure notifications** (#573).
  `simple_module_newsletter` adds an optional `notifications` Python extra
  (`simple_module_notifications>=0.0.21,<0.1`) and registers two notification
  kinds (`newsletter.campaign_sent` and `newsletter.campaign_failed`) with
  English and German labels and message copy (reusing the existing
  `sending.paused_code.*` catalogue for automated pause reasons). Completing a
  campaign notifies its author (`Campaign.created_by`) with delivery counts
  (classifying zero-sent campaigns with failures or hard bounces as failed,
  and all-skipped/suppressed campaigns distinctly from failures) and a link to
  `/admin/newsletter/campaigns/{id}/report` (or `/admin/newsletter/campaigns/{id}`
  on failure). Automated delivery or freeze pauses notify the author post-commit
  inside savepoint-isolated preparation, while manual pauses stay silent.
  Delivery verifies current `newsletter.view` and list visibility post-commit
  through `principal_for` and `can_read_campaign_list` (fail-closed, so pauses
  caused by a missing or inaccessible list stay silent), deduplicates completion
  per campaign and failures per `(campaign_id, revision)`, and degrades cleanly
  when `simple_module_notifications` is absent, disabled, or unavailable.
- **events: automatic registration, change, and cancellation notifications** (#573).
  `simple_module_events` adds an optional `notifications` Python extra
  (`simple_module_notifications>=0.0.21,<0.1`) and registers three notification
  kinds (`events.registration_confirmed`, `events.event_changed` [digestible],
  and `events.event_cancelled`) with English and German labels and message copy.
  Updating key details (schedule, location, texts, or reinstatement) or
  cancelling a published event or occurrence—including clearing an override on
  an active series when it reinstates a cancelled occurrence or restores a
  changed schedule—notifies eligible followers in bounded 500-recipient
  keyset batches, verifying active account status, tenant membership,
  `events.view`, and current `visible_events()` access per recipient and
  rendering localized titles, bodies, and links in each follower's locale.
  Bulk `.ics` imports and import previews suppress notifications. The
  registration contract `sm_events.contracts.registration.admit()` adds an
  optional, validated `user_id` parameter for authenticated registration
  providers (anonymous public registrations omit it) to send
  `events.registration_confirmed` notifications deduplicated per inserted seat.
  All notification database reads and writes run inside savepoints (with
  external email/live delivery after commit) and degrade cleanly when
  `simple_module_notifications` is absent or not mounted.
- **notifications: Web Push delivery channel (VAPID)** (#570). Added an opt-in
  Web Push delivery channel (`channel="push"`) to `simple_module_notifications`:
  DB-backed VAPID settings (`push_enabled`, `vapid_public_key`, sealed
  `vapid_private_key` integrated with `scripts/reencrypt_secrets.py`, and
  `vapid_subject`), tenant-scoped `notifications_push_subscription` table
  (Alembic migration `95a779498362`, capped at 20 devices per user),
  subscription management endpoints under `/api/notifications/push/...`, a
  built-in push service worker at `/notifications/sw.js`, and a per-kind
  `push` column plus device subscribe/unsubscribe control on
  `/notifications/preferences`. Delivery uses pure-Python RFC 8291
  (`aes128gcm`) payload encryption and RFC 8292 VAPID ES256 headers with
  SSRF/DNS-rebinding guards, automatic stale subscription pruning on `404`/`410`,
  and retry backoff on transient `429`/`5xx`/timeout errors.
- **workflows: automatic approval and failure notifications** (#573).
  `simple_module_workflows` adds an optional `notifications` Python extra
  (`simple_module_notifications>=0.0.21,<0.1`) and registers two notification
  kinds (`workflows.approval_requested` and `workflows.run_failed`) with
  English and German labels. Parking a bound approval wait notifies the
  assigned user or eligible role holders (honouring combined `user_id` +
  `role` bindings, active status, multi-tenant membership, and bounded
  500-recipient batching) with a link to `/admin/workflows/inbox`; replaying a
  completed wait mints a new wait occurrence so the re-opened approval
  notifies again while ordinary redeliveries stay deduplicated. Failing a run
  (including `stuck` sweep failures) notifies the run's initiator with a safe
  step/code summary (never raw exception text) and includes the
  `/admin/workflows/{run_id}` link only when the initiator holds
  `workflows.view`. All notification imports and dispatches degrade cleanly
  when `simple_module_notifications` is absent or unavailable.
- **notifications: admin delivery dashboard** (#572). Added the tenant-scoped
  admin delivery dashboard at `/admin/notifications/deliveries`
  (`Notifications/Deliveries`) and JSON endpoints
  `GET /api/notifications/admin/deliveries` and
  `POST /api/notifications/admin/deliveries/{id}/retry`. Displays delivery
  counts by status, skipped-reason breakdown, and the 50 most recent failures
  without exposing PII or notification content. Introduces `notifications.view`
  for read-only dashboard access and activates `notifications.manage` (with
  CSRF protection) for retrying failed deliveries (both mapped to `admin` by
  default).
- **realtime: optional cross-replica stream caps** (#552). Added the
  restart-required `cross_replica_caps` setting (off by default) to enforce
  per-user, per-tenant and per-IP SSE stream caps across replicas using shared
  framework semaphore leases namespaced by installation ID (requires a shared
  Redis or shared database lease backend). Leases use a 3× heartbeat TTL,
  refresh on heartbeats, bound ASGI sends to the remaining lease lifetime,
  close streams with `bye` (`lease_lost`) on refresh failure, and fail closed
  with HTTP 503 (`stream_limits_unavailable`) when the lease backend or
  installation identity is unavailable.
- **pagebuilder, news, images: realtime background job progress** (#551).
  `simple_module_pagebuilder`, `simple_module_news`, and `simple_module_images`
  add an optional `realtime` Python extra (`simple_module_realtime>=0.0.21,<0.1`)
  and require `@simple-module-py/realtime>=0.0.20` as a frontend peer dependency.
  Background workers broadcast post-commit progress and terminal invalidations
  on `pagebuilder.bulk_alt_text:<job_id>` (`pagebuilder.edit`),
  `news.translation_job:<job_id>` (`news.edit`),
  `images.collection:<collection_id>` (`images.view` + view access), and
  `images.collection_jobs:<collection_id>` (`images.view` + edit access).
  Active job UIs subscribe via `useRealtime`, catch up on stream open, slow
  polling to a 15 s safety-net reconciliation timer while SSE is open, and fall
  back to fast interval polling when realtime is unavailable or disconnected.
- **billing: realtime checkout and subscription invalidation** (#550).
  `simple_module_billing` adds an optional `realtime` extra
  (`simple_module_realtime>=0.0.21,<0.1`) that broadcasts post-commit
  invalidations on `billing.subscription:<subject>` whenever a subscription
  snapshot is applied. The Billing page subscribes via `useRealtime`, skips
  interval polling during checkout activation while the stream is open
  (reconciling once on open and before timeout), and falls back to polling
  `/api/billing/status` during checkout activation when realtime is
  unavailable, disconnected, or in suspended-org restore mode.
- **notifications: one-click email unsubscribe** (#571). Immediate and digest
  notification emails now emit RFC 8058 `List-Unsubscribe` and
  `List-Unsubscribe-Post: List-Unsubscribe=One-Click` headers when an HTTPS
  `public_base_url` and host `secret_key` are configured and the link fits
  SMTP's header line limit. Anonymous
  `GET`/`POST /notifications/unsubscribe/{token}` routes verify 14-day
  HMAC-SHA256 tokens (with `SM_SECRET_KEY_PREVIOUS` rotation support and
  multi-tenant host isolation) without CSRF or session cookies: `GET` renders a
  stateless confirmation page, and `POST` turns email off for the notification's
  kind (immediate) or all kinds (digest) while ignoring deleted recipients or
  non-members.
- **notifications: hardening and per-tenant hourly cap** (#578, #576). Preferences
  reads now load all registered kinds in one query and writes use dialect-aware
  upserts preserving `last_digest_at`; the inbox Inertia shared prop is lazy and
  `mark_read` uses `UPDATE ... RETURNING`; live inbox reloads preserve loaded
  pages without skipping gaps or resurrecting cleared rows; `immediate_per_hour`
  now honours a per-tenant `sm_notifications.immediate_per_hour` setting override;
  delivery triage, deadline release, and digest skips batch their fenced updates;
  delivery kicks track enclosing savepoints; runtime settings and `public_origin`
  stay in sync with worker hydration; and the email locale catalogue reader is
  aligned with the repo parity family.
- **search: behaviour change** (#583). The admin index page and admin JSON
  search now require `search.view`, matching the menu item; source read
  permissions alone return 403. Management permissions and public search are unchanged.
- **workflows: console polish** (#553, part of #564). Users show by name
  (full name, else email; unknown ids stay raw) on the runs list, run page,
  approval page and inbox; dates follow the console language; a bad `?page=`
  is page 1 instead of a 422; a finished run's open wait reads "Closed";
  Cancel run asks first; cancel, retry and replay show a success toast; an
  over-long note says so and note boxes count to 2000; the demo start keeps
  its approval link in a dialog with Copy; "Initiator" reads "Started by" (as
  in German); a long step error wraps; a run parked on a wait reloads every
  15 s; a cut definitions failure message ends with `…`.

- **Menus:** adopt framework 0.0.53's Content, Engagement and Organisation
  groups and nested module entries. Record types and Image collections are
  under admin Data; platform Billing under Access; Workflows, Search index
  and AI under System with AdminLayout. My approvals and My registrations
  stay personal app-sidebar entries with their existing URLs and access gates.
- **AI view URL:** settings move from `/ai/` to `/admin/ai/`. Old `/ai` and
  `/ai/...` links permanently redirect with HTTP 308, preserving the path,
  query and method. JSON APIs remain under `/api/ai/...`.
- **host: framework pins bumped to 0.0.53** (Python and npm packages).
  `runtime.context` (`sm_context`) and `runtime.schedule` (`ScheduledJob`)
  first shipped in 0.0.52; `simple_module_workflows` requires
  `simple_module_core>=0.0.53` (menu keys and groups) and
  `simple_module_background_tasks>=0.0.52`.
- **chat: requires `simple_module_ai>=0.0.20`** (#542). The chat UI renames
  threads through `PATCH /api/ai/threads/{id}`, which first shipped in ai
  0.0.20; chat 0.0.20 declared `>=0.0.18`.
- **chat: generic and customizable empty-state copy** (#599). Default
  `chat.empty.description` copy in English and German is now module-agnostic,
  and `<ChatPanel />` / `<ChatDrawerHost />` accept optional `emptyTitle` and
  `emptyDescription` overrides.

### Added

- **notifications: new `simple_module_notifications` module** (#401, #574, #575, #579). In-app
  inbox (`/notifications`) with live updates, anchor rows, remembered active tab,
  accessible tabs, immediate unread reconciliation on mark-all-read, per-kind
  channel preferences with unsaved-changes guard, restored email toggles, and
  localised kind labels (with optional `NotificationKind.label` fallback), a
  `notify()` contract other modules call (never commits; recipients are user
  ids; relative or same-origin links) and `notify_in_worker()` (with
  `TenantUnbound`) for Celery tasks and workflow steps (opens and commits its
  own tenant-scoped session and resolves host origin/settings), email delivery
  through a database outbox on the `notifications` Celery queue with an hourly
  cap, a daily digest and a daily retention prune, plus the
  `captured_notifications` test fixture. The host's `demo.approval` workflow
  gains a `notify` step. `NotificationsBell` is exported but not mounted until
  the framework topbar slot exists (simple_module_python#1395). See
  `modules/notifications/docs/`.

- **workflows: approval page** for emailed approval links. `GET
  /admin/workflows/approve?t=<token>` shows the request to any signed-in user
  the token's binding allows, with Approve/Reject and a note; every unusable
  link reads "no longer valid". `sm_workflows.contracts.approval_path(token)`
  builds the link, `POST /api/workflows/approve` answers it, and the demo
  start returns `approval_path`. The page answers only a wait the run is
  parked on (earlier it shows "not ready" and the POST answers `not_ready`
  without consuming the token) and sends `Referrer-Policy: same-origin`.
- **workflows: "My approvals" inbox.** `GET /admin/workflows/inbox` lists the
  open waits the signed-in user may answer (bound to them or their role;
  unbound ones only with `workflows.resume`), newest first, with a note box and
  Approve/Reject per row. `POST /api/workflows/inbox/{run_id}/{name}/resume`
  answers one, and the menu item needs no permission. The approval page's
  "no longer valid" state links to the inbox.
- **workflows: definitions page.** `GET /admin/workflows/definitions` lists
  each registered workflow (version, earlier versions, input model) with the
  workspace's run counts per status, stuck runs and the last failure, links to
  the runs filtered by name, and shows names that have runs but no registered
  definition under "Not registered".
- **realtime: new `simple_module_realtime` module** (#514). Tenant-scoped
  SSE invalidations with a `useRealtime` hook for Inertia partial reloads;
  admin diagnostics at `/admin/realtime/` under System.

- **search: new `simple_module_search` module** (#399). Unified full-text
  search index (`TSVector` + GIN on Postgres, escaped `ILIKE` fallback on
  SQLite) with optional `sm_ai` hybrid semantic RRF ranking, durable
  `search_outbox` + Celery draining, `smpy search` CLI (`import`, `flush`,
  `status`, `pause`, `resume`), admin console (`/admin/search/`), public site
  search (`/search`, `/{locale}/search`), `SiteSearch` PageBuilder Puck block,
  and optional read-only `ChatProvider` (`search__query`).
- **pagebuilder, news, images, events, records: optional `SearchSource`
  integrations** (#399). Each module registers an optional `SearchSource`
  (`pages`, `articles`, `images`, `events`, `records`) and enqueues outbox
  updates without hard-depending on `simple_module_search`. Enforces SQL-level
  visibility policies (`ImagesCollectionPolicy`, `CalendarPolicy`), zero-PII
  indexing, and public-only/non-embeddable indexing for `records`.
- **workflows: new `simple_module_workflows` module** (#515). Durable,
  replayable async workflows on the database and Celery, with no new
  infrastructure: `@workflow` definitions, persisted `run.step`, `run.sleep`
  and `run.wait_for`, single-use HMAC-derived resume tokens (hashed at rest,
  bound to run, wait, tenant and optionally actor), idempotent starts,
  versioning with `previous_versions`, a `workflows` Celery queue with a 30 s
  sweep watchdog (also a `workflows.sweep` `ScheduledJob`), an admin console
  (`/admin/workflows`: cancel, retry, replay from a step, resume a wait),
  and `WorkflowTestRunner` / `fake_workflows` test helpers. See
  `modules/workflows/docs/`. `make worker` now serves the `workflows` queue.
  The run page reloads itself while a run moves.
- **chat: configurable `ChatDrawerHost` trigger placement** (#1371). New
  `hideOn(page)` and `triggerClassName` props, plus a `chatTrigger: false` page
  prop, let apps move or hide the floating trigger per page. Defaults unchanged.

### Fixed

- **search: SQLite indexing timestamps** (#584). Normalize document sort dates
  to UTC-aware values for every provider, treating naive timestamps as UTC, so
  news and records indexing no longer fails on SQLite timezone loss.

### Removed

- **news: retired legacy `/admin/search` screen and sidebar item** (#399).
  Replaced by the unified `/admin/search/` console in `simple_module_search`.

## 0.0.20

### Added

- **chat: generic cross-module workspace assistant** (`simple_module_chat` /
  `@simple-module-py/chat`, #536). Adds the `ChatProvider` contract, the
  `/chat/` console workspace, `<ChatDrawerHost />` slide-over drawer, HITL
  draft approvals, thread rename/filter/Markdown export, and the extension
  guide (`modules/chat/docs/extending.md`).
- **pagebuilder, news, images, analytics, newsletter, events: workspace chat
  providers** (#537, #538). Registers editorial and aggregate-only read tools,
  HITL draft-creation actions where applicable, and active-screen
  `context_resolver`s. Tools return editorial metadata and aggregate metrics,
  never individual user, subscriber or attendee records.

## 0.0.19

### Removed

- **pagebuilder_remote: dropped before its first release.** The
  `smpy_pagebuilder_remote` CLI provider (#478) is removed. PageBuilder's admin
  API accepts API tokens, so `simple_module_remote` already generates a command
  for each token-capable operation; the curated
  pull/push/diff commands are dropped with it.

## 0.0.18

All nine `simple_module_*` packages are on PyPI. The release stopped before
tagging because the new `smpy_pagebuilder_remote` upload failed; `v0.0.18` was
tagged afterwards on the staged commit the packages were built from.

### Added

- **ai: extensible agentic backend, multi-tier models, Thread Store, and TanStack AI SSE streaming**.
  Added optional `fast` and `vision` model tiers (with automatic fallback to `chat`),
  agent usage guardrails (`agent_max_requests`, `agent_max_tokens`,
  `agent_request_timeout_seconds`, `thread_retention_days`, attachment limits),
  and unified Admin Settings UI cards; added fail-closed multi-tenant
  `ai_threads`/`ai_messages` tables with image-stripping serialization and
  retention cleanup (`purge_expired_threads` + optional Celery beat task);
  added `AgentRegistry`, `PermissionedToolset`, Pydantic AI 2.x
  `run_agent`/`stream_agent` with HITL tool approvals, zero-dep
  `TanStackEventEncoder`, in-handler turn metering (free on verified HITL
  resumes), and `/api/ai/agents` + `/api/ai/threads/*` HTTP/SSE endpoints.
- **host: install optional framework modules** (#403). Mounted
  `simple_module_api_tokens`, `simple_module_audit_log`, `simple_module_mail`,
  `simple_module_feature_flags`, and `simple_module_site_lock` (`==0.0.51`) in
  the demo host with Alembic migration `37a5a0f0faab` creating the
  `api_tokens`, `audit_log`, and `feature_flags` tables (`site_lock` defaults
  to unlocked).
- **pagebuilder, news: cross-module media-usage contract** (#452).
  PageBuilder exposes `pagebuilder.contracts.media_usage` (`MediaUsageRef`,
  `MediaUsageChecker`, `register_media_usage_checker`) so sibling modules report
  references to PageBuilder media assets per tenant. News registers a checker
  covering article `og_image`, `draft_data`, and `published_data`; checked
  deletes (`DELETE /api/pagebuilder/uploads/{id}/checked`) now return 409 with
  both page and external references unless `?force=true` is passed, and the
  Media Library delete dialog lists sibling references with a force-delete
  confirmation.
- **newsletter: third-party runtime dependency notices** (#422). Documented
  `cryptography`, `pydantic-settings`, `aiosmtplib`, `email-validator`, and
  `Babel` with their licenses in `modules/newsletter/NOTICE` and added a wheel
  check ensuring `NOTICE` files ship in `.dist-info/licenses/`.
- **pagebuilder, news: editor CSP notice for external embeds** (#410). Added an
  editor-only notice on pagebuilder's `Iframe` and `Video` (YouTube/Vimeo)
  blocks and news' `Embed` block explaining that external embeds require the
  host's production CSP (`frame-src`) to allow the embed origin.

### Fixed

- **records: CAPTCHA loading and CSP guidance under framework nonce CSP**
  (#409). `CaptchaWidget` now propagates the page's CSP nonce when creating the
  provider script dynamically (compatible with `'strict-dynamic'`), `RecordsModule`
  registers a CSP provider contributing the active CAPTCHA provider's
  `frame-src` and `connect-src` origins automatically, and `captcha.csp_warning`,
  settings docstrings, and docs no longer direct operators to add `script-src`
  to pagebuilder's `public_csp`.

### Removed

- **ai, billing, news, pagebuilder, records: remove expired 0.0.14 moved-path
  aliases** (#319, #337). Deleted the `core/moved_paths.{py,json}` import hooks
  and tables, `install(__name__)` calls, `#319` `__getattr__`/`__all__`/`__path__`
  lending hooks, legacy `web/csrf.py` alias targets (`ai`, `news`, `records`),
  468 TypeScript/CSS re-export stubs, and the `scripts/moved_paths*` generator
  and checks. Replaced `modules/pagebuilder/package.json`'s `main`/`types` with
  `exports` (`"."` and `"./widgets-base.css"`), and updated
  `host/client_app/styles.css` to import `@simple-module-py/pagebuilder/widgets-base.css`.

## 0.0.17

### Added

- **ai: slot status and a shared metered call** (#386, #387).
  `sm_ai.contracts.status()` returns local `chat`/`embedding` booleans without
  network calls or key material; signed-in Inertia pages receive them as `ai`.
  `call()` resolves with transport retries disabled, meters one `ai.requests`,
  executes text or structured output with optional images, and raises stable
  `AiCallError` codes. Request callers reuse `RequiresAiRequest` charging,
  refunds and idempotency; workers use `consume_requests`. Images delegates
  provider execution while retaining privacy checks and once-per-lease claims;
  its AI extra now requires `simple_module_ai>=0.0.17`.

- **pagebuilder: API-token access for admin reads and writes** (#478). Admin
  reads accept tokens scoped to edit, publish or approve (`x-sm-token: true` in
  OpenAPI); writes retain their own permission checks and rely on framework
  0.0.50's token-aware CSRF handling, with `view_route_offenders` verified clean.

- **news: include `slug` on public `GET /api/news/categories` items** (#486).
  Each item now returns `{category, slug, count}` using the stored category slug
  (`null` for unformalised free-text categories without a managed row), so hosts
  can link directly to `/<prefix>/category/<slug>` even when a category has a
  custom or renamed slug.

### Changed

- **Demo host:** upgrade framework PyPI and npm packages from 0.0.47 to 0.0.50;
  port file ownership and OAuth token/identity migrations, and update typed
  framework imports and their minimum versions. All add-ons now need framework
  0.0.50 for these area paths. Removed the obsolete Users token-secret setup.
- **Events:** use the framework's live `principal_for` for reminders and import
  slices, including tenant-role access and worker-side account revocation (#430).
  Captured import permissions remain a one-hour ceiling.
- **records: move HTTP DTOs to `sm_records.web.schemas`** (#376), keeping
  `sm_records.contracts` for cross-module contracts with explicit exports.
  Deprecated aliases preserve the moved `sm_records.contracts.*` paths until 0.0.17.

### Fixed

- **events/records: public registration references use calendar and event slugs** (#427).
  Panel props, queries and signed form tokens no longer reveal internal event UUIDs. Every load
  and submit resolves the current public reference; renamed slugs or changes to publication or
  privacy expire an open form. An opaque HMAC binding also expires a form when its slug is reused
  by another event. Stored registrations and seat counters are unchanged.
  The admin registrants list resolves current event titles in batches for each signup's language,
  preserving stored snapshots. Records' events extra requires events 0.0.17 for `resolve_public`.
- **host: serve `/favicon.ico` instead of 404** (#474). The demo host now serves
  a built-in ICO icon anonymously at `/favicon.ico` (`GET`/`HEAD`, unthrottled)
  and redirects to `/api/branding/favicon` when branding has a custom favicon
  configured.
- **images, newsletter: public image byte routes use their own per-IP rate limit** (#458). Public image renditions, display copies, and originals (`/api/images/public/c/{slug}/images/{id}/r/{size}`, `…/display`, `…/original`) and the newsletter brand logo (`/newsletter/brand/logo`) now carry a dedicated `600/minute` per-IP rate instead of spending the host's `rate_limit_public` budget, while collection pages and JSON APIs keep the host rate.
- **events: German public pages no longer log a React `use()` error** (#489). `PageLocale` keeps a stable `<Suspense>`/`use()` path across cold and cached renders and starts preloading the document's language chunk earlier at module load.
- **records, events: public registration and website submission forms speak the page's language** (#488). `RegistrationPanel` and `RecordFormRender` wrap their public form tree in records' `<PageLocale>` provider so form labels, validation errors, and confirmation text follow the page's content locale instead of the visitor's console language cookie.
- **news validates and sanitises article body links and embed sources** (#364).
  `PUT /api/news/articles/{id}/body` and uploaded `news/` bundle sections now check body documents
  using the same link rules as pagebuilder (`news.content.links`, parity-checked against
  `pagebuilder.content.links`): `Embed.url`, `Video.url` and `Audio.url` accept only `http(s)` or
  relative URLs, and `Sources.items`, `href`/`*Href` props and Markdown links accept only
  `http(s)`, `mailto`, `tel` or relative addresses. The `Embed`, `Video`, `Audio` and `Sources`
  blocks also sanitise their URLs at render via `news/ui/utils/safeLinks.ts`.
- **images' share picker masks email addresses and filters substring matches** (#407).
  `GET /api/images/collections/{id}/share-candidates` now shares events' masking and filtering
  rules: partial-address queries no longer match, nameless or address-shaped labels are masked, and
  an address is shown in full only when `q` equals it (case-insensitive).
- **images, ai and events reject cloud metadata and control endpoints in the shared SSRF guard**
  (#426). `url_safety.is_public_address` now checks `ALWAYS_DENIED` (moved from events'
  `policy.py` into all three parity copies), refusing Azure's wireserver (`168.63.129.16`),
  Alibaba (`100.100.100.200`), Oracle (`192.0.0.192`), and IPv6 metadata/control ranges plus
  their IPv6-embedded forms.

## 0.0.16

### Added

- **news: reusable public metadata** (#446). `ArticleHead`, `ArchiveHead`, their
  prop types and `safeJsonLd` are exported from `@simple-module-py/news` so host
  page replacements keep the stock metadata and JSON-LD escaping.

- **pagebuilder: reusable public layout** (#443). A tenant-bound
  `contracts.public.layout_props` and lazy `PublicSiteLayout` package-root export
  let sibling reader pages reuse the site's header, navigation and footer.

- **news: media-library image picker** (#441). With PageBuilder and media read
  access, choose an article's share/cover image or body Image from its library;
  an empty Image alt text is filled from the asset. URL entry remains available.

- **events: external calendar subscriptions** (PR 10 of the events module, the last). A calendar
  shows an external `.ics` feed read-only (marked External, plain text, never re-published or
  reminded), added in a Subscriptions dialog. The address is stored encrypted (`enc:v2:`, a fifth
  copy of the stored-secret crypto, rewritten by `scripts/reencrypt_secrets.py`) and shown only as
  `https://host/…`; a worker fetches it through a pinned, bounded client that resolves and checks
  every address and every redirect and never lets an exception or log carry the address. New
  settings `subscription_refresh_minutes` and `allow_private_subscription_urls`, new migration
  `d1847b1d68bb`, and the `events.refresh_subscriptions` beat task (worker needs a secret key).
  events joins images and ai in keeping a parity-checked SSRF guard.

- **events and records: event registration** (PR 9 of the events module). An event can offer
  registration on this site: the editor's Registration section sets the seats, a window, whether the
  remaining seats show and a reminder lead, and picks (or creates) a records registration form; the
  public event page shows a panel that registers a visitor and says what the occurrence offers now
  (open, few seats left, full, closed); "My registrations" lists a signed-in user's own and cancels
  them. Events owns the seats (an atomic counter per occurrence that never oversells) and records owns
  the person (the registration is a record of kind `registration`); `sm_events.contracts.registration`
  is the seam. Hosts run the `events` migration `00a990d5c813`; records' `events` extra needs events
  `>=0.0.16`. Limits to know: **a seat is taken when the address is confirmed** on a double opt-in form
  (the default) and at submit on a single opt-in form, where anyone can take seats without confirming
  an address (the editor warns, and a captcha is recommended); **there is no waitlist** (a confirmation
  that finds the event full is refused and the record stays pending until it expires, one hour by
  default); a submit always answers the same neutral 202 whether or not the address already
  registered, and what happened is told only by mail; the public submit is bounded **per event** by
  the form's total (`public_submissions_type_rate`, charged after the captcha), a higher per-event
  attempts bucket, per IP (IPv6 by /64, now for every submission form) and per address (3 mails a
  day), so raise the total before a large event opens; **the registration token and the panel carry
  the event's internal id** (signed, not secret; it leaks nothing today, and slug-based public
  surfaces are a tracked follow-up); the confirm and cancel links are the same signed pages as
  records' other tokens and their `?t=` is redacted from logs (a proxy must do the same). A moved
  event's registrations follow its new date; trashing an event keeps its registrations. See
  `modules/records/docs/registration.md`.

- **events: reminders** (PR 8 of the events module). A signed-in user follows a published event
  with lead times of 15 minutes, 1 hour, 1 day or 1 week and gets one email per occurrence and lead
  from the new `events.reminders` beat (every minute, `events` queue): at most once (a claim row is
  committed before any send, a failed or unfinished send is never retried), re-checked at send time,
  never for a cancelled, skipped, unpublished or invisible occurrence, times in the event's zone. The
  Reminders page lists a user's follows (an event they can no longer see is an opaque row they can
  remove) and gives managers counts only; calendars can suggest their own lead times. Hosts run the
  `events` migration `19adf24acec2`, add `events.reminders` to the worker's tasks (the `events` queue
  is already served) and need a mail transport that delivers and `public_base_url`. The worker builds
  the host app headless (about 16 s and 200 MB once per process, never provisioning a secret key) and
  grants no more access than a request would. Events now depends on `babel` and `jinja2`.

- **events and newsletter: the pagebuilder blocks and the event card** (PR 7 of the events module).
  Events contributes `UpcomingEvents` and `EventsCalendar` to pagebuilder's palette (the optional
  `pagebuilder` extra), reading three anonymous routes under `/api/events/public/`; they show only
  published events of public calendars, fetched at request time. `sm_events.contracts.cards` gives a
  sibling the public projection of an event, and newsletter gains an Event card (the `events` extra,
  snapshotted when inserted and refreshed on request, dates in the event's own timezone and a link
  to its `.ics`). Newsletter now depends on `babel`. Pagebuilder is unchanged: a page holding an
  events block still renders where events is not installed.

- **events: private feed links and `.ics` import** (PR 5 of the events module). A signed-in user
  gets a private subscription link for any calendar they may view (`/events/feed/<token>.ics`,
  token stored only as a SHA-256, shown once, revocable, one `404` for every refusal), and the
  Import events screen reads an `.ics` file through a bounded parser, shows a preview and
  creates drafts, idempotently by `UID`. Hosts run the `events` migration `6dedd89ae3a8`
  and add `events.run_import` and `events.janitor` to the worker's tasks. Imported
  repeating UTC events keep UTC.
  An import publishes nothing on the bus, in process or durable (documented in the plugin guide).

- **events: a new module** (`simple_module_events`, #400): calendars with private,
  internal and public visibility, shared through the sharing module, the
  Calendars and Categories screens and their API. Hosts add the dependency
  and run the `events` migration. Calendars carry a nullable `owner_name` (an
  active member's display name, never an address; a failing directory or
  membership lookup, a failed query included, leaves it blank without failing
  the request). Names are single line (control and direction characters are
  a 422), and a name with no slug-able characters gets the slug `calendar` or
  `category`.
- **events: events, recurrence, occurrences and workflow** (PR 2 of the events
  module). Events have a text in each content language (a rich-text
  description cleaned by an allow-list), one-off, all-day and recurring
  schedules on the event's own wall clock and timezone, overrides that skip,
  cancel or move one occurrence, and revisions. `GET /api/events/occurrences`
  and `sm_events.contracts.occurrences` read any range within fixed bounds
  (366 days, 2,000 items). Events move draft, in review, published, directly or
  on a schedule; a published or scheduled event can be changed only with
  `events.publish`; every write carries `expected_revision` (409 `stale`). The
  console gets an Events list and an editor with a conflict panel and the
  revision history. **Upgrading:** run the host's new migration (a `note`
  column on `events_revision`), and start Celery beat and a worker for the
  `events` queue (`events.publish_due`) or scheduled events never publish.

- **events: the calendar** (PR 3 of the events module). `/admin/events/` is now
  a calendar (it used to redirect to Calendars): month, week, day and list views
  with calendar and category filters, a calendar-time or my-time toggle, state in
  the URL, create by click or drag-select, drag and resize with a "this one or
  all" prompt for series, and a Move dialog as the keyboard path. A drag writes
  the event's own wall clock and never rewrites a rule. The reusable `Calendar`
  component (`@simple-module-py/events`) takes a fetcher, calendars, optional
  `editing` and render slots. **New dependency:** FullCalendar 7 (MIT, `^7.1.5`; the lockfile holds the resolved version)
  and `temporal-polyfill`; the grid is a lazy chunk of about 295 kB (81 kB gzipped) plus 17 kB (4 kB gzipped) of CSS; the Temporal polyfill is a shared 65 kB (22 kB gzipped) chunk that the calendar, list and editor pages load. No
  migration.

- **events: the public site** (PR 4 of the events module). A public calendar's
  published events are served to anonymous visitors under `public_prefix` (default
  `/events`, restart-only) with `/{locale}` prefixes: an upcoming list with a
  read-only calendar tab, calendar pages, event pages (`?date=` selects one occurrence
  of a series; moved and cancelled ones are shown), `.ics` files and subscription feeds
  (`RRULE`, `EXDATE`, `RECURRENCE-ID` with `TZID`), `Event` JSON-LD and a sitemap at
  `{prefix}/sitemap.xml`. Drafts, internal and private calendars, trash and other
  tenants answer one identical `no-store` 404. Renaming a calendar's slug records a
  redirect (`301`, the `.ics` too). `calendar`, `c`, `api`, `feed` and `sitemap` are
  reserved slugs. **New settings:** `public_prefix`, `public_title`,
  `public_cache_seconds`. **New dependency:** `icalendar` (BSD-2-Clause, `>=7,<8`).
  **Upgrading:** run the host's new migration (`events_calendar_redirect`). Add
  `Sitemap: https://<site>/events/sitemap.xml` to `robots.txt`. Feeds carry time zone
  definitions for the next 20 years.

- **events: extensions, a plugin registry and the final bus events** (PR 6 of the events
  module). A second package can add its own dates to a calendar (a source), add an event type
  with its own validated `extra` and contribute UI, from `events_extensions.py` and
  `events-extensions.ts` (`sm_events.contracts.extensions`, `@simple-module-py/events`). Plugins
  load in the web process and on a worker's first registry read, then the registry freezes;
  install them identically in every image. A plugin call runs on its own database connection
  with a time budget, a call and item cap and validated output; a failing source is a status in
  the calendar. Admins enable sources per calendar in the Sources dialog (`PUT
  /api/events/calendars/{id}/sources` needs the `sources_version` a GET returned). The occurrences
  read answers `sources`, the public API and feeds call only `public` sources, and a failed public
  answer is not cached. An event of an uninstalled type keeps its `extra` untouched. Bus events:
  `EventUnpublished`, `EventReinstated`, `OccurrenceSkipped`, `EventRestored` and `EventUpdated`
  join the four from PR 2, are also published durably (outbox, at least once, no ordering) and the
  scheduled publish now announces `EventPublished` through the worker's bus. Guide:
  `modules/events/docs/extensions.md`.
- **records: dates on events calendars** (the optional `events` extra, floor 0.0.16): the source
  `records:dates`, `sm_records.contracts.dated` (published records of a type the caller may read,
  in a date window, tenant pinned) and the calendar's settings section and detail.

### Security

- **pagebuilder's admin reads need a pagebuilder permission** (#346). Signing in
  used to be enough to read every draft, its revision history, the unpublished
  site layout and the media library, over the API and on the screens (the
  draft preview included), which on a host with self-registration or customer
  accounts meant every customer. Now a signed-in user needs one of
  `pagebuilder.edit`, `pagebuilder.publish` or `pagebuilder.approve`, and gets
  `403 Permission required: pagebuilder.edit` otherwise. Pages, Site layout and
  Media library leave the sidebar on the same condition. A signed-out request
  answers as before. news' admin search shows its Pages and Media sections only
  to such a reader too. **Upgrading:** give every account that edits the site
  one of the pagebuilder roles (see "Roles" in
  `modules/pagebuilder/docs/operations.md`); no migration is needed.
- **pagebuilder refuses an unsafe block link on save** (#354). A page draft or
  the site layout whose blocks carry a link outside `http`, `https`, `mailto`,
  `tel` or a relative address (`javascript:`, `data:`, `vbscript:`, …), in any
  `href`/`…Href` prop or a Markdown link in text, is a 422 naming the block and
  the field. An `Iframe` or `Video` block's `src` may only be `http(s)` or
  relative. An uploaded bundle is refused the same way. Every block now renders
  its links through one helper, `safeHref` (frames through `safeFrameSrc`), so
  a value stored earlier shows as `#` (a frame as the empty block). React and
  the public CSP already kept such a link from running; this keeps it out of
  the data other consumers read. A leading space no longer hides a scheme from
  `isSafeHref`.
- **pagebuilder strips camera metadata from uploads** (#356). A JPEG, PNG or
  WebP original is stored without EXIF (GPS, device, serial, capture time), XMP,
  IPTC or comments, its ICC profile kept; `size_bytes` is the cleaned file's. A
  JPEG is re-saved with its own quantisation tables and its EXIF orientation
  applied; a multi-picture JPEG (MPO, as phones save photos) keeps only its
  primary picture, as a plain JPEG. A JPEG's segments are all checked, between
  progressive scans too, and a JFIF or JFXX thumbnail counts as metadata.
  Whatever follows a JPEG's end (a motion photo's video and trailer) goes too: a
  JPEG with nothing else to remove is cut losslessly at its true end, found by
  walking its markers, or re-saved when they do not lead to one (a truncated
  file from a camera or scanner). A PNG or WebP is not re-encoded: its metadata
  chunks are dropped and the compressed picture copied byte for byte, so a
  16-bit PNG keeps its depth and a lossy WebP loses no quality. Only a still
  WebP or 8-bit PNG with an EXIF orientation is turned and re-saved. Animated
  PNG (APNG) and WebP are cleaned the same way, every frame kept and none
  turned. GIF is stored untouched, and so is a file with nothing to remove. It
  fails closed: a file that cannot be read, parsed or re-saved, or an animation
  with a frame that does not decode, is refused with `415`
  `image_metadata_not_removed` (the console says why), never stored with its
  metadata; an animation whose frames total over ten times the pixel limit is a
  `413`. The new setting `media_strip_metadata` (on by default) turns it off.
  Not retroactive: files already in the library keep their metadata. The media
  and snapshot settings moved to `pagebuilder.core.settings_media`
  (`PagebuilderSettings` inherits them, so nothing changes for a caller), which
  lists them first on the Settings screen.
- **Stored credentials survive a `SM_SECRET_KEY` rotation** (#351, ai, billing,
  newsletter, records). Each module now encrypts under its own key (HKDF-SHA256
  of the secret, info `<package>:settings`) and writes `enc:v2:…`; every module
  also decrypts with the keys in the new `SM_SECRET_KEY_PREVIOUS` (one key or a
  JSON list, from the environment or `.env`; read only for a value the current
  key does not open, so a malformed value — an error naming the variable, never
  its value — never breaks what the current key opens), and the new
  `scripts/reencrypt_secrets.py` re-encrypts every stored secret under the
  current key, all or nothing, never printing a value. A stored value with an
  unknown `enc:` version is refused instead of being used as plaintext. The
  unreadable-key errors name `SM_SECRET_KEY_PREVIOUS`. Signed things (sessions,
  newsletter unsubscribe/open/click links, records' form tokens and confirmation
  links, images' upload tickets) are not covered. Procedure:
  `docs/secret-key-rotation.md`.
- **records stores the CAPTCHA secret encrypted** (#350).
  `public_submissions_captcha_secret` was kept in the settings table in the
  clear; it is now stored `enc:v2:…` whichever way it is saved (the Settings
  screen and `scripts/set_setting.py` store the encrypted value, never the text
  typed), and decrypted per submission. A secret that no key opens refuses
  submissions with `503 captcha_unavailable`, logged by field name only. The
  framework's `smpy settings import-from-env` still stores what it imports as
  written; a CAPTCHA secret imported that way is encrypted at the next start. The
  field is typed `str | None` (a JSON string for `set_setting.py`:
  `'"<secret>"'`). `scripts/set_setting.py` now stores any JSON field as its
  type dumps it, as the Settings screen does, and no longer echoes a value the
  screen would mask.
- **ai checks where a base URL points before sending the key there** (#347).
  `chat_base_url` and `embedding_base_url` must be `http(s)`, and their host
  must resolve only to public addresses: loopback, private, link-local (the
  cloud metadata address included), CGNAT, multicast, reserved and mapped or
  tunnelled forms of those are refused on save (a `422` naming the setting to
  turn on) and again at every request. The SDK clients for OpenAI,
  `openai_compatible`, Anthropic and Google all get an HTTP client pinned to the
  validated address (the name stays the `Host` and TLS name), so a DNS answer
  that changes after the check cannot redirect the key. A local endpoint such
  as Ollama or an in-network gateway needs the new SYSTEM setting
  `allow_private_base_url`, off by default, which only a holder of
  `settings.edit` can change (a **Network** card on the AI page). `POST
  /api/ai/test` and `/api/ai/models` now answer a stable `code`
  (`base_url_refused`, `unreachable`, `connection_refused`, `timeout`,
  `unauthorised`, `http_error`, …) with a fixed message, translated in the
  console, instead of the provider's error text, which is logged server-side
  only. ai now depends on `httpx2` directly (already installed through the
  SDKs). Details: "Base URLs and the network" in `modules/ai/docs/operations.md`.
- **newsletter test sends go only to vouched-for addresses** (#348). A test used
  to go to any five addresses, suppressed ones included, and returned the
  relay's reply text. Now each recipient must be the caller's own address, an
  active account of the campaign's organisation (the framework's user
  directory, plus membership of the bound tenant on a multi-tenant host), or one
  of the new SYSTEM setting `test_send_extra_recipients` (up to 20, for a shared
  review inbox; on the Settings page); any other answers
  `recipient_not_allowed`. An address with a `complaint` or `unsubscribed`
  suppression in the tenant answers `suppressed`. Neither is sent, writes an
  attempt row or uses budget. A result is now `{recipient, outcome, code}` with
  a stable `code` (`smtp_250`, `smtp_550`, `dispatch_busy`); `detail` is gone
  from the response and kept in the attempt ledger and the server log. The
  test-send dialog names each refusal. Suppression keys and address
  comparisons now use one canonical form everywhere: the local part NFC and lower-cased, the domain as
  email-validator normalises it (IDNA 2008, so `xn--fa-hia.de` is `faß.de`). A
  suppression written under one spelling of a domain covers every spelling, a
  fullwidth or ligature local part is a different mailbox (and is not vouched
  for), and ASCII addresses keep their keys. The table stores only the hash, so
  every lookup also tries the old `strip().lower()` key of the spelling it has,
  until newsletter's first published release, when that legacy lookup can go;
  newsletter is not yet published, so no migration or other upgrade step
  applies. Details:
  `modules/newsletter/docs/sending.md`.
- **records' anonymous listing has its own, smaller query bounds** (#349). A
  public listing or stats request takes at most 3 `filter` terms, of which at
  most one may be `contains` (an unindexed `ILIKE '%term%'` scan), and answers
  `400` with `code` `too_many_filters` or `too_many_contains` beyond that; one
  request could ask for twenty substring scans before. On Postgres the query
  runs under a 5 s `statement_timeout` (`SET LOCAL`), and a cancelled query is
  a `503` with `code` `query_timeout` instead of a 500. The admin API keeps
  `max_filter_terms`, and the records list and stats blocks send one term each.
  Details: "Public read API" in `modules/records/docs/api-reference.md`.
- **images' share picker no longer lists the user directory** (#357).
  `GET /api/images/collections/{id}/share-candidates` answers `[]` for a `q`
  shorter than three characters (an empty one included) without searching, and
  is rate-limited to 60 requests a minute per user. On a single-tenant host an
  account that could create a collection could page through every user's name
  and address with an empty or one-letter query. The share dialog says "Type at
  least 3 characters to search." until then. Details: "Sharing" in
  `modules/images/docs/access.md`.
- **Absolute URLs built from the client's `Host` header are caught** (#355).
  pagebuilder and news build canonical, `og:url`, `hreflang`, feed and sitemap
  links from the request when `public_base_url` is blank; billing did the same
  for Stripe's Checkout and portal return URLs when `return_base_url` was. Now:
  while `public_base_url` is blank, every such pagebuilder and news response
  (pages and their 304s, archives, the feed, the sitemaps, the generated
  `robots.txt`) adds `Host` to `Vary`, so a shared cache cannot hand one host's
  links to another; and a single-tenant host outside `development`/`testing`
  logs a startup warning naming the setting. A multi-tenant host, where blank
  is right, gets the `Vary` and no warning. On a single-tenant host the host's
  own `public_base_url` now stands in for a blank module setting in all three
  modules. billing refuses Checkout and the portal with 409
  `return_base_url_missing` when neither is set on a single-tenant host outside
  `development`/`testing`; it is checked only once Stripe would need the URLs,
  so `checkout_unavailable`, `plan_not_found` and `no_customer` still answer
  first, and a multi-tenant host keeps the request's origin. The billing screens
  say so; the Connection page says the field is required in production.
  **Upgrading:** on a single-tenant production host, set the host's
  `public_base_url` (or each module's own setting). Details:
  the `public_base_url` / `return_base_url` rows in each module's
  `docs/operations.md`.
- **pagebuilder and news refuse a read with no tenant bound** (#335). They now
  install the fail-closed ORM guard records, images and newsletter already had:
  an ORM statement or flush on one of their tables with nothing bound raises
  `TenantUnbound` instead of returning every tenant's rows, so a future entry
  point that forgets to bind fails loudly. The schedulers' tenant scan and
  pagebuilder's boot-time media scan are tagged as deliberate cross-tenant
  reads, and `pagebuilder.contracts.search` now binds the tenant its caller
  names (a caller bound to another tenant gets `TenantIsolationError`), as the
  cards contract already did. The five guard copies are parity-checked. Billing
  has no `MultiTenantMixin` table, so it has no guard. No migration is needed.

### Changed

- Mark ai, analytics, billing, events and newsletter catalogues as admin audience
  (#417): anonymous Inertia i18n JSON loses 136,045 bytes in English and 154,295
  in German (uncompressed); events keeps its bundled public translations and
  newsletter its server-rendered copy. Modules with shared public strings stay public.

- **The demo host runs framework 0.0.47** (was 0.0.44). The host ports the
  one new framework revision, `e480d7dd348f` (`users_oauth_account` profile
  columns), and adds `c7a41e9d2b60` of its own, which retypes
  `users_access_token.expires_at` on SQLite only (Postgres is unaffected), so
  `alembic check` is clean on both for a fresh database and one built before the
  bump. The flat import paths
  0.0.44 deprecated are removed by the framework in 0.0.46; no module imports one.
  **Upgrading:** since 0.0.45 a response's own `Content-Security-Policy` is kept beside the
  app policy and both are enforced (framework #870), where the app policy used to
  replace it. pagebuilder's `public_csp` now defaults to `frame-ancestors 'none'` alone
  (was a full policy with `script-src`, `style-src` and the rest; news' is empty), so
  a host that stored no value sends only that: the app policy governs scripts,
  styles and fonts, and public pages are not framed, not even by the same origin.
  Under 0.0.44 the module's header had *replaced* the app policy, so its
  `frame-ancestors 'none'` was the one in force; the new default keeps that. A host
  that saved a value, the old default included, keeps sending exactly it beside the
  app policy; check it against that policy, since it can only restrict further and
  cannot carry the per-request nonce (a `script-src` in it blocks the host's own
  scripts). Reset the field to its default, or set it to `frame-ancestors 'none'`, to
  adopt the new default; a host that stored an empty value keeps sending no header.

- **news, pagebuilder, analytics and records settings use the framework's
  `DbBackedSettings`** (#345), as ai, billing, images and newsletter already
  did, instead of each carrying its own `settings_customise_sources` (records'
  `StoredSourcesOnly` mixin is gone). Behaviour is unchanged: the same fields,
  defaults and validators, no environment, `.env` or secrets-file source. No
  dependency floor moves; `DbBackedSettings` has shipped since framework 0.0.33.
- **pagebuilder has a TypeScript entry point** (#337).
  `@simple-module-py/pagebuilder` (`pagebuilder/index.ts`, the package's
  `main`) exports what other modules use to contribute blocks:
  `registerPuckBlocks`, `registeredBlocks`, `lazyBlock`, `StatsView`,
  `ArticleCardsGrid`, `Section`, `createImageField`, `mediaLibraryAdapter`,
  `isSafeHref` and `safeHref`. news, records and images import only these now,
  and `scripts/check_ts_imports.py` (`make lint`, CI) refuses a deep import
  into another module's package (`@simple-module-py/<module>/<file>`, or a
  relative path into `modules/<other>/`). Nothing breaks: deep paths into
  pagebuilder, the 0.0.14 moved-path stubs included, still resolve until
  0.0.17, when pagebuilder gets an `exports` map. A host or module that
  imports pagebuilder's files by path should import from the package root
  instead; the widget stylesheet will then be
  `@simple-module-py/pagebuilder/widgets-base.css`.
- **A module reaches a sibling's Python only through its `contracts`** (#336).
  `scripts/check_sibling_contracts.py` (`make lint`, CI) now also fails on any
  import of `<sibling>.<anything but contracts>` in a module's non-test code:
  plain and from-imports, and `import_module`/`find_spec` strings. Its
  allow-list is empty. The reads that broke the rule go through contracts now:
  - ai's `RequiresAiRequest` imports `sm_billing.contracts.RequiresQuota`
    (new), and ai has a `billing` extra (`simple_module_billing>=0.0.16`).
    **Upgrade billing with ai:** ai 0.0.16 next to billing 0.0.15 refuses to
    start (`RuntimeError` naming the fix) rather than serve AI requests
    unmetered. Without billing nothing changes.
  - news reads its content languages through the new
    `pagebuilder.contracts.site` (`content_locales(app)`, `supported()`,
    `default()`, `resolve()`, …), not `pagebuilder.core.locales` and
    `app.state.pagebuilder`. Its `pagebuilder` extra's floor is now 0.0.16.
  - records' CAPTCHA startup check reads `site.public_csp(app)`. Its
    `pagebuilder` extra's floor is now 0.0.16.
  - newsletter asks `news.contracts.articles.mounted(app)` and
    `pagebuilder.contracts.cards.mounted(app)` (new), not `app.state`.
  - records' newsletter contract writes (`unsubscribe`, `set_tags`,
    `create_list`, `add_tag_choices`, `import_subscribers`) take the caller's
    `app` (`None` in a worker), not a `settings: RecordsSettings` argument.
    Records reads its own settings from that app, or with `settings_for` in a
    worker. `newsletter_import` no longer exports `RecordsSettings`. These
    contracts first ship in 0.0.16, so no released caller breaks.
- **Every module's console uses the framework's CSRF token** (#342). The
  token is now the framework's `csrfToken` shared prop, which every signed-in
  page carries, read through `currentCsrfToken` from `@simple-module-py/ui`.
  ai, images, news, newsletter, pagebuilder and records no longer share their
  own `csrf_token` prop. Their `share_csrf_token` hooks are gone, and so are images'
  and newsletter's `web/endpoints/csrf.py`. analytics drops its `csrf_token`
  page prop and its `ui/utils/csrf.ts`. Each remaining `ui/utils/csrf.ts` only
  adds the header to the module's own `fetch` (and pagebuilder's upload XHR)
  and translates the framework's 403. A token no longer outlives a page that
  carries none (a sign-out). billing's `api()` is built on `apiFetch`, and
  keeps passing its pages' own `csrf_token`. **Scripted clients** that read
  `csrf_token` from an ai, images, news, newsletter, pagebuilder, records or
  analytics page should read `csrfToken` instead. The `web/csrf.py` of ai, news
  and records stays only as the target of the deprecated `<module>.csrf` alias
  until 0.0.17 and shares nothing. Floors: `simple_module_hosting>=0.0.38` for
  ai, news and pagebuilder, and `@simple-module-py/ui>=0.0.38` as every module's
  peer. The four `ConfirmDialog` copies stay: `ConfirmActionDialog` has no
  trigger or async `onConfirm`, so it cannot show the refusal in the dialog.
- **records' services are grouped by feature** (#343). The private helpers of
  `sm_records.records.services` moved, unchanged, into one subpackage per
  feature: `imports/` (`_import_*`), `delete/` (`_lifecycle`, `_delete_locks`,
  `_delete_plan`, `_empty_trash`, `_forget_deliveries`), `expansion/`
  (`_expand_*`), `referrers/` (`_referrer*`), `translations/`
  (`_translation*`), `type_writes/` (`_type_*`), `claims/` (`_claims`,
  `_unique_claims`, `_uuids`), `reindex/` (`_reindex_markers`, `_titles`) and
  `schema_changes/` (`_dry_run`, `_duplicates`, `_invalid`, `_orphaned`,
  `_pending`, `_preview`, `_rollback`). The public services (`records`,
  `types`, `errors`, `import_`, `expand`, `public_stats`, …) and the helpers
  several features share (`_common`, `_payload`, `_lock`, …) stay in
  `services/`. Nothing outside records imported a moved module, so the new
  paths get no alias; the 0.0.13 aliases (`sm_records.services._claims`, …)
  now point at the new locations and still go in 0.0.17.

### Deprecated

- **`enc:v1:` stored secrets** (ai, billing, newsletter). Still read, with one
  warning per field, until **0.1.0**. Run `scripts/reencrypt_secrets.py`, or
  re-save each secret, to rewrite them as `enc:v2:`.

### Upgrading

- Stored secrets: nothing is required. Existing `enc:v1:` values keep working, and records
  encrypts a plaintext CAPTCHA secret in place at the first startup (a warning
  says so). Downgrading to 0.0.15 after a secret was saved again (or
  re-encrypted) leaves it unreadable there (`enc:v2:`); re-enter it after a
  downgrade. records now depends on `cryptography>=42`.
- **ai: a private base URL needs `allow_private_base_url`** (#347). A slot
  pointing at a local or in-network endpoint (Ollama, vLLM on
  `http://vllm:8000/v1`, `http://127.0.0.1:…`) stops working on upgrade: calls
  fail and **Test connection** says the base URL was refused. Turn on **Allow
  private base URLs** on the AI page (needs `settings.edit`), or run
  `python scripts/set_setting.py sm_ai allow_private_base_url true`. A client of
  the probe routes that read `error` should read `code`.

### Fixed

- **analytics: reuse host configuration and support skipped pages** (#483, #477).
  The adapter caches configuration per origin and tenant for three minutes,
  shares in-flight requests and backs off for 30 seconds after failures. Its
  optional `shouldTrack` callback also applies to the initial page, so hosts can
  exclude error components.
- **analytics: clearer property setup and reliable admin reports** (#475, #477).
  Setup copy is host-neutral, activity rows say Pageview and the empty state
  names its five-minute window. Property validation appears beside its fields
  with specific route errors; expired sessions return to sign-in. Source tabs
  wrap within the panel, and the initial Inertia event no longer repeats the
  first report request.
- **analytics: the framework doctor no longer reports SM003 for the dashboard
  page** (#482). The page was rendered correctly; the doctor could not see its
  name through `constants`, so the name now sits beside the `render` call.
- **analytics, events, images, news, newsletter, pagebuilder: the package root
  resolves from an installed wheel** (#472, #473). A wheel carries the module's
  `package.json` inside the package, but its `exports` (pagebuilder: `main` and
  `types`) still named the source-tree path, `./<package>/index.ts`, which does
  not exist there. A host that installed from PyPI got `TS2307` from `tsc` and
  `UNLOADABLE_DEPENDENCY` from `vite build` for
  `import … from '@simple-module-py/analytics'`. The wheel's copy now says
  `./index.ts`. Hosts that worked around it with
  `@simple-module-py/<module>/index` keep working.
- **pagebuilder: a leftover `SM_PAGEBUILDER_*` environment variable is reported at
  boot** (#459). Settings are database-backed since 0.0.15, so such a variable does
  nothing; a deployment that still set `SM_PAGEBUILDER_MEDIA_ROOT` booted, served
  no images and wrote uploads to the default directory with no hint why. Each
  variable now gets one warning naming it and the setting to store instead, and
  the "media row(s) have no file" warning names `SM_PAGEBUILDER_MEDIA_ROOT` when
  it is set. Values are never logged; the boot does not fail.
- **news: public head tags follow client-side visits** (#462). Archive and article
  pages share the server-resolved head values with Inertia, keeping canonical,
  social, language, feed and structured-data tags current without duplicates or
  stale tags after navigation.
- **pagebuilder: warn before overwriting another editor's site layout** (#466).
  Header/footer saves and revision restores send `expected_updated_at`; a stale
  write returns 409 `layout_conflict` without changing the layout or its history.
  The screen offers Reload (discard local changes) or Overwrite (repeat the refused
  save or restore deliberately), reusing the page editor's write queue and each response's version. API callers
  that omit the token keep the existing behaviour.

- **pagebuilder: lazy media gallery** (#455). Image fields, the MediaPicker block
  field and the stats widget now share the lazy gallery used by news, keeping
  its dialog and list out of public entry chunks. Package-root exports and
  picker callbacks are unchanged; the gallery loads when first opened.

- **pagebuilder: warn before overwriting another editor's draft** (#448).
  Draft saves and autosave send `expected_updated_at`; a stale write returns
  409 `page_conflict`. The editor pauses saves and offers Reload (discard local
  changes) or Overwrite (save deliberately). Draft and workflow writes share a
  queue and advance the version from their responses. API consumers and bundles
  that omit the token retain the existing behaviour. A trashed or deleted page
  answers editor writes with 404 `page_not_found`; the editor shows a deletion
  notice and stops all queued saves and Overwrite until Reload or navigation.
  Refused schedules leave the stored badge unchanged. Publish conflicts are
  explained inside the dialog with its submit action removed; the banner has
  spaced, wrapping actions and replaces duplicate toolbar conflict messages.
- **news: small defects on the article screens** (#449). Unpublish refused with the
  stale-write conflict now shows that message in its dialog instead of a generic
  one. An empty or invalid URL says why Save is disabled. The German tag input's
  placeholder is no longer clipped. An article that is not found says so in the
  header and the tab title instead of "Loading…". A draft with a go-live time is
  listed as "Draft · scheduled for …" (the list API gains an editorial-only
  `scheduled_at`). "Publish now" is hidden, on the list and the edit screen,
  from a user without `news.publish`.
- **news: public pages use the language of their address** (#450). On
  `/de/news/` the module's own strings (search box, pager, "Subscribe by RSS")
  now come from the German catalogue for a visitor whose browser asks for
  English, as pagebuilder's chrome beside them already did; the default
  language's address stays English whatever the browser asks for. A content
  language the console has no catalogue for keeps the reader's language.
- **news: article head tags no longer double after hydration** (#451). The
  canonical link, `og:*`, `article:*`, `twitter:*` and JSON-LD the server writes
  into a public article carry Inertia's `data-inertia` key, and `ArticleHead` and
  `ArchiveHead` render the same keys, so the browser keeps one of each instead of
  two.
- **events: public head tags no longer double after hydration** (#461). The
  canonical link, `hreflang` alternates, calendar feed link, `og:*`, `twitter:*`,
  `robots` and JSON-LD the server writes into a public event or listing page carry
  Inertia's `data-inertia` key. Corresponding `PublicHead` tags use the same keys
  (it now also renders `twitter:card` and `twitter:image` on an event page), so
  matching tags share one copy after hydration. The page receives the values the
  server wrote (`head` prop: title, description, canonical, image, robots, feed
  link) and `PublicHead` renders only those, so a tag cannot change or vanish when
  the script runs.
- **pagebuilder: a page's images no longer count against the visitor's request
  budget by default** (#442). The media prefix is registered with `rate="off"`,
  matching the host limiter's built-in exemption for `/static/`. If a host has set
  `media_url_prefix` so that another public route lies inside it, media keeps the
  host rate and a warning is logged, so that route is not unlimited too. Before,
  each image request counted against the host's `rate_limit_public` (120 a minute
  per address by default), so a visitor who opened a few image-heavy pages got
  `429` in place of images.
- **news: Reload after a stale-write conflict resets the whole edit screen** (#444).
  Main fields, search settings, schedule, review notes and history show the
  server's current state; rejected values are discarded before another save.
  Successful card saves still preserve unsaved edits elsewhere on the screen.
- **news: Delete moves an article to Trash** (#445). The Delete action on the
  article list and the edit screen moves the article to Trash, where it can be
  restored; permanent deletion is on the Trash screen only. The Categories screen
  says how to manage a category that was entered on an article, and names the
  system category in the console language. The article list drops a filter whose
  option has gone, and refreshes after acting on an article that is already gone.
- **news: saving after another save on the article screen** (#444). The edit
  screen keeps the article's version current after every write it makes (search
  settings, schedule, publish and review actions, revision restore, tags), and
  sends its writes one at a time, so a second Save is no longer refused with
  "changed somewhere else". A change made by someone else is still refused, on
  every one of those writes, with the message in the console language; the
  screen then asks for a reload before it saves again. The API accepts an
  optional `expected_updated_at` on those writes and marks the refusal with the
  code `article_conflict`. A write on an article that was trashed or deleted
  meanwhile says so and stops offering Save; the API answers it with a JSON 404
  carrying the code `article_not_found`.
- **news: starting the same app twice** (#447). News registers its
  content-bundle section once per registry, so a second lifespan start of the
  same app no longer fails; a different section under the name `news` is still
  refused.
- **news: public site layout** (#443). Articles and every archive, including
  search results and localized routes, reuse pagebuilder's header, navigation
  and footer where mounted. Standalone rendering is unchanged. Related stories
  exclude the current article and its translations and stay in its language.
- **news: draft preview layout** (#443). Draft previews reuse the site's frame
  in the article's language and the admin request's tenant, with the preview
  banner above sticky site headers.

- **news: gallery share images work in social previews** (#441). Public article
  metadata now makes relative image paths absolute using the configured public
  base URL (or request origin), while stored media references stay relative.
- Every package's `Repository` URL, and images' import User-Agent, name the
  repository by its current name, `antosubash/smpy_modules`; they still named
  the old `simple_module_python_modules`.
- **billing's last four bare `commit()` calls are `finalize_session`** (#340):
  the webhook claim and finish, the seat-quantity push and the default-plan
  seed. None queued `on_commit` work, so nothing changed today, but a later
  `set_status` inside one would have suspended a tenant while every member's
  cached view said active. billing's `test_commit_sites.py` allowed those four;
  its allow-list is now empty, so any `.commit()` in `sm_billing` fails it. The
  seat push also calls the provider
  between two short transactions instead of inside an open one.

- **newsletter requires records, news and pagebuilder 0.0.16** (#333). Its
  floors said 0.0.13, but the `contracts` modules it imports
  (`sm_records.contracts.newsletter`, `.newsletter_admin`, `.newsletter_import`,
  `news.contracts.articles`, `pagebuilder.contracts.cards`) are in no release
  before this one, so a host with an older sibling installed kept it and
  newsletter failed at boot with `ImportError`. `scripts/check_sibling_contracts.py`
  (in `make lint` and CI) now fails when a sibling floor's release tag lacks a
  contract module or name its dependant imports.
- pagebuilder and news no longer send `public_csp` on a `304 Not Modified`
  (#322). The browser merges a 304's headers into the cached page, so the
  module's policy replaced the page's nonce-based one (before framework 0.0.45;
  since then it sits beside it and blocks the nonce'd scripts), and after
  revalidation every script was blocked: a blank page in development, and in
  production the nonce'd scripts and any `register_csp_sources` allowance. A
  browser that already merged the old header keeps it until it next fetches
  the page in full.
- pagebuilder's roles `pagebuilder_editor`, `pagebuilder_publisher` and
  `pagebuilder_approver` can be assigned in the users admin (#320). They were
  mapped to permissions in code, but no `users_role` row existed for them, so
  they never appeared in the role list. The demo host's revision `541bfbe29a28`
  creates the missing rows. **Upgrading:** migrations belong to the host, so a
  consuming host copies that revision into its own history; see "Roles" in
  `modules/pagebuilder/docs/operations.md`.
- pagebuilder and news emit valid JSON-LD for a document containing `<!--`
  (#353). The escape was `<\!--`, and `\!` is not a JSON escape, so a strict
  parser rejected the whole block. Every `<` is now written as `\u003c`.
- The demo host's editor finds wheel-installed modules' blocks on any Python 3
  version (#341). `host/client_app/blocks.ts` globbed `python3.12` only, and a
  glob that matches nothing is silent. A host copied from this one should make
  the same change.
- `.env.example` ships no secret values (#352). It held placeholders whose
  wording neither framework check refuses, so a hand-copied file would have run
  production with a session key and token-signing keys published here. Now
  there is nothing to keep by mistake: production refuses to boot without the
  two users token secrets, and the host generates `SM_SECRET_KEY` itself.
  `make env` appends a generated value for all three.
- newsletter's operations guide says the web process and its workers must
  reach Postgres directly or through a session-mode pooler (#344). The dispatch
  lock is a session-level advisory lock, which PgBouncer in transaction mode
  breaks: sends time out on the lock (`dispatch_busy`), or two senders overrun
  the budget.
- The repo has a `SECURITY.md` (#358): report a vulnerability privately through
  GitHub, not in a public issue.
- **CI tests the Python and Node the image ships** (#359). The Dockerfile's
  runtime stage runs Python 3.14, but every test job ran 3.12, so the
  interpreter the demo image runs had never executed the suite and nothing
  backed the modules' `requires-python = ">=3.12"` above the floor. The
  Python-tests job is now a matrix of 3.12 and 3.14 (its checks are
  `Python tests (pytest, 3.12)` and `Python tests (pytest, 3.14)`), and the
  Docker job loads the image it builds, starts it in production mode and waits
  for `/health/live` (`Docker image (build + boot)`), printing the container's
  logs. CI and the release workflow run Node 26, the `ui` stage's major, instead
  of 24.
- **Every module's suite runs on Postgres, ai's included** (#360). The Postgres
  job named each module and its `ci_<module>` database by hand, so ai never ran
  there and a new module would have been skipped until someone edited the
  workflow. `scripts/pytest_modules_pg.sh` now walks `modules/*/` as
  `pytest_modules.sh` does, creates each module's database and reports every
  module even after one fails (one step, `Run pytest (each module, Postgres)`).
- **The nightly framework-latest run can fail** (#360). It was
  `continue-on-error`, so a framework release in the modules' range that broke a
  module showed up only to someone who opened the run; its nightly runs had been
  green.
- **ci.yml pins its actions by commit SHA** (#360), with the release in a
  comment, as `release.yml` and the e2e setup action already did, and so do
  `framework-latest.yml` and `images-models.yml`: a tag can be moved by whoever
  controls the action's repository. ci.yml also states `permissions: contents:
  read` instead of relying on the repository's default token setting.
- **A Python type checker runs in `make lint` and CI** (#338): basedpyright in
  pyright's basic mode over every `contracts/` package and the code in other
  modules that calls one (the `[tool.pyright]` include list in the root
  `pyproject.toml`, to be widened module by module). What it found is fixed
  without changing behaviour: SQLModel column expressions in those files go
  through `col()`, the bundle protocol's `count_label_keys` is a
  `ClassVar[Mapping]` (news' section did not match it), images' `user_subject`
  returns `None` for a missing owner before calling billing instead of relying
  on `ValueError` from `str(None)`, and newsletter's import upload error reads
  `detail` only where it exists. Ruff's flake8-bandit rules (`S`, except
  `S101` for type-narrowing asserts) are on too;
  pagebuilder's and news' ETag hashes say `usedforsecurity=False`, and each
  deliberate production case carries a `# noqa: Sxxx` with its reason.
- **CI runs images and newsletter through a real broker** (#339). Every e2e
  spec runs Celery eager, which has its own code path, so the one production
  uses had unit tests only. The new job `Background tasks (Redis + Celery
  worker)` starts the host non-eager on Postgres with a Redis service, one
  worker (`images`, `newsletter`, `celery` queues) and one beat, and
  `scripts/bg_tasks_smoke.py` uploads an image and waits for its pipeline to
  settle, then imports a subscriber and sends a campaign on the console
  transport until the `newsletter.dispatch` beat marks it sent. The host,
  worker and beat logs are printed when it fails. `docs/module-layout.md` now
  says new background work goes through `background_tasks`, and lists the
  in-process loops, post-response jobs and `on_commit` tasks as legacy, to move
  when next touched.

## 0.0.15

### Deprecated

- **The paths that 0.0.14 moved work again, as deprecated aliases, until 0.0.17
  (#319).** This covers ai, billing, news, pagebuilder and records.
  - Python: importing an old dotted path, such as `from pagebuilder.service import
    PagesService`, returns the module at its new path. It is the same object, so
    classes, tables and state are shared. The import raises a `DeprecationWarning`
    that names the new path and points at the importing line.
  - TypeScript and CSS: every old file under `components/`, `hooks/` and `utils/`
    (and pagebuilder's `conversion/`, `fields/`, `translation/`) is back as a
    re-export stub, marked `@deprecated`.
  - The full old-to-new list is each package's `core/moved_paths.json`.
  - Change your imports to the new paths before 0.0.17, which deletes the aliases.

### Fixed

- `from pagebuilder import locales` (and the same in news and records) returns
  the real `core.locales` module again. In 0.0.14 it imported the data-only
  `locales/` directory as an empty namespace package, and the failure only showed
  later, as an `AttributeError` on `locales.is_default`.

## 0.0.14

### Changed (breaking)

- **ai, billing, news, pagebuilder and records follow the module layout**
  (`docs/module-layout.md`). Their sources moved with no aliases. 0.0.15 restores
  the old paths for two releases (see above).
  - Python: root modules moved into `core/`, `web/` (endpoints, services, deps,
    access) and one folder per domain. Old `endpoints/` became `web/endpoints/`.
  - TypeScript: `components/`, `hooks/` and `utils/` moved to `ui/components/`,
    `ui/hooks/` and `ui/utils/`. Pagebuilder's `conversion/`, `fields/` and
    `translation/` moved under `ui/` as well.
- Moves that are not a straight directory move:

  | Module | Old | New |
  | --- | --- | --- |
  | pagebuilder | `pagebuilder.service` (`PagesService`) | `pagebuilder.content.service.pages` |
  | pagebuilder | `pagebuilder.service.*`, `pagebuilder.snapshots.*` | `pagebuilder.content.service.*`, `pagebuilder.content.snapshots.*` |
  | pagebuilder | `pagebuilder.locales`, `.settings`, `.permissions`, `.tenancy` | `pagebuilder.core.*` |
  | pagebuilder | `pagebuilder.media_service`, `pagebuilder.og_image` | `pagebuilder.media.*` |
  | pagebuilder | `listMedia`, `uploadMedia` in `utils/api` | `ui/utils/mediaApi` |
  | records | `sm_records.services.*`, `sm_records.index.*`, `sm_records.seed.*` | `sm_records.records.services.*`, `.records.index.*`, `.records.seed.*` |
  | records | `sm_records.services` (package exports) | `sm_records.core.services` |
  | news | `news.endpoints.api.articles` | `news.web.endpoints.api.articles` and `._article_listing` |
  | billing | `sm_billing.plans` (`PlanService`, `PlanError`, `seed_default_plan`) | `sm_billing.plans.service` |
  | billing | `sm_billing.admin` | `sm_billing.web.services.admin` and `.subscription_list` |
  | billing | `sm_billing.teardown` | `sm_billing.subscriptions.deletion.teardown` and `.tenant_deleted` |
  | ai | `sm_ai.metering` (`RequiresAiRequest`, `register_meter`, `billing_metering_installed`) | `sm_ai.metering.requests` |

- pagebuilder and news need `@puckeditor/core ^0.24` (was `^0.23`).
