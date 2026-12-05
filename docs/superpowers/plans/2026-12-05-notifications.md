# Notifications Module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A distributable `notifications` module: the `notify()` contract, an in-app inbox, per-user preferences, email (immediate and daily digest) and a live unread count over realtime.

**Architecture:** `notify()` writes inbox and delivery rows in the caller's transaction. A Celery `notifications` queue (on-commit kick plus a one-minute beat sweep) sends the email deliveries, resolving addresses through the user directory via a headless worker app (the events pattern). The UI is two Inertia pages and a bell component, refreshed by `useRealtime`.

**Tech Stack:** FastAPI, SQLModel, Celery (`simple_module_background_tasks`), Inertia + React 19, `@simple-module-py/ui`, `simple_module_realtime`.

**Spec:** `docs/superpowers/specs/2026-12-05-notifications-design.md`

## Global Constraints

- Module dir `modules/notifications`, package `sm_notifications`, dist `simple_module_notifications`, npm `@simple-module-py/notifications`, version `0.0.20` (lockstep; `bump_version.py --check-current`).
- Framework deps are ranges with floors: `simple_module_core>=0.0.52,<0.1`, `simple_module_db>=0.0.50,<0.1`, `simple_module_hosting>=0.0.50,<0.1`, `simple_module_inertia>=0.0.44,<0.1`, `simple_module_background_tasks>=0.0.52,<0.1`. Sibling: `simple_module_realtime>=0.0.21,<0.1  # floor: realtime first ships in 0.0.21`.
- Python 3.12 floor. 300 lines per `.py`, `.ts` and `.tsx` file. All literals the hardcoded-strings check scans go in `sm_notifications/core/constants.py`.
- Every table has `MultiTenantMixin`. Every entry point binds a tenant (copy of `sm_workflows/core/tenancy/`, added to `scripts/tests/parity_tenancy.py`).
- Settings are DB-backed (`DbBackedSettings` + `register_module_settings`): `retention_days=90`, `immediate_per_hour=20`, `digest_hour_utc=7`, `email_enabled=True`.
- Limits: 500 recipients per call, `title` ≤ 200, `body` ≤ 2000, `link` ≤ 2000, 200 deliveries per tick, 5 attempts, 50 items per digest, unread count capped at 99.
- Forbidden link query keys: `token`, `t`, `code`, `otp`, `key`, `sig`, `signature`.
- Every UI string goes through `t(keys.notifications.…)` in both `en.json` and `de.json`. `i18n_audience="admin"`.
- Isolation-safe shell: one plain command per Bash call, literal paths, `git -C /home/anto/worktrees/smpy_modules/feat-issue-401-notifications`. Pytest with `PYTEST_WORKERS=8`, targeted tests while iterating, no full suite per task.

## Review Focus

1. **Another user's notification id** in the read, mark-read or realtime subscribe paths must answer 404 or refuse, never leak or mutate. Owned by T5.
2. **A link with an encoded scheme** (`/\evil.com`, `//evil.com`, `javascript:`, `https://other.host/`) must be refused by `notify()`. Owned by T3.
3. **A recipient who left the tenant**, or is unverified, before delivery must be skipped and never emailed. Owned by T6.
4. **A worker retry after a send succeeded but the commit failed** must not send twice past one retry: the delivery row is claimed with an attempt bump before sending, and marked `sent` right after. Owned by T6.
5. **A preferences PUT naming an unknown kind or channel** must answer 422, not store junk rows. Owned by T4.

---

### Task 1: Scaffold and wire the module

**Files:**
- Create: `modules/notifications/{pyproject.toml,package.json,tsconfig.json,hatch_build.py (byte copy of workflows'),README.md}`, `sm_notifications/{__init__.py,module.py,index.ts,locales/en.json,locales/de.json}`, `sm_notifications/core/{__init__.py,constants.py,settings.py}`, `sm_notifications/core/tenancy/` (copy of workflows', renamed), `sm_notifications/ui/utils/i18n.ts` (copy of workflows', `NAMESPACE='notifications'`), `tests/{__init__.py,conftest.py,pg_support.py,test_module.py}` (copied from workflows and adapted)
- Modify: root `pyproject.toml` (testpaths, pyright include `modules/notifications/sm_notifications/contracts`), `host/pyproject.toml` (dependency and workspace source), `scripts/check_rules.py` (module tuple), `scripts/tests/parity_tenancy.py` and `parity_families.py` (tenancy and `pg_support` copies), `host/tests/test_host_boots.py` (`test_notifications_registered`), `host/tests/test_menu_labels.py` (count 30 → 31), `uv.lock`, `package-lock.json`

**Interfaces:**
- Produces:
  - `constants.MODULE_NAME="Notifications"`, `PACKAGE="sm_notifications"`, `LOCALE_NAMESPACE="notifications"`, `ROUTE_PREFIX_API="/api/notifications"`, `VIEW_PREFIX="/notifications"`
  - `PERM_MANAGE="notifications.manage"`, `QUEUE="notifications"`, `TASK_DELIVER="notifications.deliver"`, `TASK_DIGEST="notifications.digest"`, `TASK_PRUNE="notifications.prune"`
  - `CHANNEL_NAME="notifications"` (realtime), `PAGE_INBOX="Notifications/Inbox"`, `PAGE_PREFERENCES="Notifications/Preferences"`
  - `NotificationsSettings(DbBackedSettings)` with the four fields
  - The module class `NotificationsModule`, with a sidebar `MenuItem` (requires_auth, no permission)

- [ ] Step 1: Write `tests/test_module.py`: the module is discovered by entry point, `meta.name == "Notifications"`, the permission group holds `notifications.manage` mapped to admin, and the settings defaults are `90/20/7/True`. Add `host/tests/test_host_boots.py::test_notifications_registered`.
- [ ] Step 2: Run `uv run --project host pytest modules/notifications/tests/test_module.py host/tests/test_host_boots.py -q` and expect a FAIL.
- [ ] Step 3: Scaffold and wire everything listed. The README is ≥500 bytes with an H1, Install and Usage (a stub that T9 completes). Run `uv lock`, `uv sync --all-packages --all-extras --no-extra anonymize` and `npm install`.
- [ ] Step 4: The tests pass. Run `uv run python scripts/check_metadata.py`, `check_rules.py`, `check_readmes.py`, `check_hardcoded_strings.py`, `check_locales.py`, `bump_version.py --check-current` and `uv run pytest scripts/tests -q`; all pass.
- [ ] Step 5: Commit `feat(notifications): scaffold module (#401)`.

### Task 2: Models and migration

**Files:**
- Create: `sm_notifications/models/{__init__.py,_base.py,notification.py,delivery.py,preference.py}`, `host/migrations/versions/<rev>_add_notifications.py`, `tests/models/test_models.py`

**Interfaces:**
- Produces:
  - `Notification(id: UUID, user_id: str(255), kind: str(64), title: str(200), body: str|None(2000), link: str|None(2000), dedupe_key: str|None(128), created_at, read_at: datetime|None)`
  - `Delivery(id, notification_id: UUID FK cascade, user_id, channel: str(16), status: str(16), attempts: int=0, next_attempt_at: datetime, sent_at, error_code: str(64)|None)`
  - `Preference(user_id, kind, channel, enabled: bool)`
  - `UserSettings(user_id, email_mode: str(16)="immediate", last_digest_at)`
  - Delivery statuses as constants `STATUS_PENDING|DIGEST|SENT|SKIPPED|FAILED`; email modes `immediate|daily|off`
  - Table names `notifications_notification|delivery|preference|user_settings`, with the unique keys and indexes from the spec. The dedupe unique key is partial (`WHERE dedupe_key IS NOT NULL`, for both SQLite and Postgres).

- [ ] Step 1: Tests: the dedupe unique key rejects a second `(tenant, user, key)` but allows two `NULL`s; `(notification_id, channel)` is unique; deleting a notification cascades to its deliveries; rows get a `tenant_id` stamped from the bound tenant.
- [ ] Step 2: Run them; FAIL.
- [ ] Step 3: Write the models. Run `make migration msg="add notifications"`, set `branch_labels=("notifications",)`, and check the revision only creates tables.
- [ ] Step 4: The tests pass. `uv run python scripts/check_migration_heads.py` reports one head. Upgrade then downgrade on SQLite works.
- [ ] Step 5: Commit `feat(notifications): models and migration (#401)`.

### Task 3: Contracts — kinds, `notify()`, fake

**Files:**
- Create: `sm_notifications/contracts/{__init__.py,types.py,kinds.py,notify.py}`, `sm_notifications/core/links.py`, `sm_notifications/testing/{__init__.py,fake.py,pytest_plugin.py}`, `tests/contracts/{test_kinds.py,test_notify.py,test_links.py}`, `tests/testing/test_fake.py`
- Modify: `modules/notifications/pyproject.toml` (`[project.entry-points.pytest11] sm_notifications = "sm_notifications.testing.pytest_plugin"`)

**Interfaces:**
- Produces:
  - `Channel = Literal["in_app","email"]`
  - `@dataclass(frozen=True) NotificationKind(key, label_key, default_channels=frozenset({"in_app","email"}), digestible=True)`
  - `register_kind(kind) -> None` (an equal re-register is a no-op; a differing one raises `ValueError`), `get_kind(key) -> NotificationKind` (`KeyError`), `all_kinds() -> list[NotificationKind]`
  - `async notify(db, *, recipients, kind, title, body=None, link=None, dedupe_key=None) -> list[UUID]`
  - `async unread_count(db, user_id: str, cap: int = 99) -> int`
  - `check_link(link: str, public_origin: str) -> str` (raises `ValueError`)
  - Fixture `captured_notifications` with `.items` (a list of `CapturedNotification(user_id, kind, title, body, link)`) and `.for_user(uid)`. It patches the notify write path so calls are recorded and the rows are still written.
  - `notify()` also registers an on-commit hook that (a) kicks `TASK_DELIVER` when email rows were created, and (b) broadcasts realtime per recipient. Both are stubs here (the `sm_notifications.delivery.kick.kick_after_commit(db)` and `sm_notifications.live.after_commit(db, user_ids)` names, with no-op bodies that T5 and T6 fill in).

- [ ] Step 1: Tests:
  - `check_link` accepts `/notifications`, `/a?b=1` and `https://app.example/x` when the origin is `https://app.example`.
  - It refuses `//evil.com`, `/\evil.com`, `javascript:alert(1)`, `https://other.example/`, `/a?token=x`, `/a?T=x` (keys compared case-insensitively) and a 2001-character link.
  - `notify` refuses an unknown kind (`KeyError`), 501 recipients, a 201-character title and an unbound tenant (`TenantUnbound`).
  - `notify` dedupes, returning `[]` for the repeat and leaving the other recipients unaffected.
  - Email delivery rows follow preferences: `immediate` gives `pending`; `daily` with a digestible kind gives `digest`; `daily` with a non-digestible kind gives `pending`; `off`, or the kind's email preference disabled, gives no row; `email_enabled=False` in settings gives no row.
  - `in_app` disabled for the kind means no inbox row and no email row.
  - `unread_count` caps at 99.
  - The fixture records calls.
- [ ] Step 2: Run them; FAIL.
- [ ] Step 3: Implement. Preference resolution lives in `sm_notifications/preferences/resolve.py`, with `async channels_for(db, user_ids, kind) -> dict[str, set[Channel]]` and `async email_modes(db, user_ids) -> dict[str, str]`, each one query per call (no N+1). The public origin is read from `public_origin()` through the app on the session when available, otherwise `""` (paths only).
- [ ] Step 4: Pass; `uv run basedpyright` is clean for contracts.
- [ ] Step 5: Commit `feat(notifications): notify contract, kinds and test fake (#401)`.

### Task 4: Preferences API

**Files:**
- Create: `sm_notifications/preferences/{__init__.py,resolve.py (from T3, extended),service.py}`, `sm_notifications/web/endpoints/{__init__.py,deps.py,preferences_api.py}`, `tests/web/{conftest.py,support.py,test_preferences_api.py}`

**Interfaces:**
- Consumes: T3 `all_kinds`, `get_kind`, the models.
- Produces:
  - `GET /api/notifications/preferences` returns `{email_mode, email_available: bool, kinds: [{key, label_key, module, channels: {in_app: bool, email: bool}}]}`
  - `PUT` takes the same shape (`email_mode` plus `kinds[].channels`); unknown kind, channel or mode → 422.
  - `deps.current_user_id(request) -> str` answers 401 when there is no user and 403 for token or service principals (`is_token_principal`).

- [ ] Step 1: Tests: GET shows the defaults; PUT persists and a GET round-trips; the unknown kind, channel and mode cases each give 422; the token principal gets 403; CSRF is required on PUT; user B's PUT doesn't change user A's rows.
- [ ] Step 2: FAIL. Step 3: Implement (routers included with `RequiresCsrf` in `module.register_routes`). Step 4: PASS.
- [ ] Step 5: Commit `feat(notifications): preferences API (#401)`.

### Task 5: Inbox API, shared prop, realtime

**Files:**
- Create: `sm_notifications/inbox/{__init__.py,queries.py,actions.py}`, `sm_notifications/live.py`, `sm_notifications/web/endpoints/inbox_api.py`, `sm_notifications/web/shared_props.py`, `sm_notifications/web/endpoints/views.py`, `tests/web/{test_inbox_api.py,test_shared_props.py,test_live.py}`
- Modify: `module.py` (register the channel in `on_startup` via `sm_realtime.contracts.register_channel(app, ChannelSpec(name=CHANNEL_NAME, authorize=_own_key))`, the shared-props provider, the view routes)

**Interfaces:**
- Produces:
  - `GET /api/notifications?unread=bool&cursor=str` returns `{items: [{id, kind, title, body, link, created_at, read_at}], next_cursor}`, 25 per page, keyset on `(created_at, id)` descending.
  - `GET /api/notifications/unread-count` returns `{unread}`.
  - `POST /api/notifications/{id}/read` returns 204, or 404 when not owned.
  - `POST /api/notifications/read-all` returns `{updated}`.
  - Shared prop `notifications: {unread: int}`, only for session users.
  - `live.after_commit(db, user_ids)` registers on commit a `broadcast(CHANNEL_NAME, key=uid, only=["notifications"], to_others=False)` per user. In a worker (no hub) it uses `broadcast_sync`.
  - Views: `GET /notifications` renders `PAGE_INBOX` with the props `{notifications page 1, unread, user_id}`; `GET /notifications/preferences` renders `PAGE_PREFERENCES`.

- [ ] Step 1: Tests:
  - List and filter, and the cursor paginates 30 rows into 25 + 5.
  - User B gets 404 on A's id for read, and A's rows never appear in B's list or count.
  - Another tenant's row is invisible.
  - read-all touches only the caller's rows.
  - The channel `authorize` is true only when `key == principal.user_id`.
  - `after_commit` broadcasts once per user, after commit only; a rollback means no broadcast (use realtime's fake hub or `set_active_hub`).
  - The shared prop is `{unread: 3}` for a user and absent for a token principal.
  - The views render with the expected component names.
- [ ] Step 2: FAIL. Step 3: Implement. Step 4: PASS.
- [ ] Step 5: Commit `feat(notifications): inbox API, shared prop and live updates (#401)`.

### Task 6: Email delivery (hard)

**Files:**
- Create: `sm_notifications/delivery/{__init__.py,kick.py,claim.py,send.py,message.py,runtime.py,worker_app.py}`, `sm_notifications/tasks.py`, `sm_notifications/task_config.py`, `sm_notifications/core/worker.py`, `tests/delivery/{test_claim.py,test_send.py,test_message.py,test_runtime.py}`, `tests/test_tasks.py`
- Modify: `Makefile` (`worker` queue list and its comment: add `notifications`), `scripts/tests/parity_families.py` (`worker_app.py` and `runtime.py` added as an adapted copy of events', if the parity tool supports renames; otherwise note why not)

**Interfaces:**
- Consumes: the models; the events `reminders/worker_app.py` and `runtime.py` pattern for a headless app, `get_user_directory(app).get_many(db, ids)`, `tenant_member_ids`; `resolve_mail_sender(db)`; `public_origin()`.
- Produces:
  - `kick.kick_after_commit(db)` enqueues `TASK_DELIVER` on commit, at most once per transaction.
  - `claim.claim_batch(db, now, limit=200) -> list[Delivery]` takes `pending` rows with `next_attempt_at <= now`, bumps `attempts` and pushes `next_attempt_at` ahead by the lease (`FOR UPDATE SKIP LOCKED` on Postgres).
  - `send.deliver_batch(runtime, db, deliveries) -> DeliveryStats`.
  - `message.render_one(notification, base_url, locale) -> MailMessage` and `message.render_digest(items, base_url, locale) -> MailMessage`.
  - Tasks `notifications.deliver` (per tenant under `tenant_scope`, the same as workflows' `run_platform`), `notifications.digest` and `notifications.prune` (T7 fills in the last two). Beat: deliver every 60 s, digest hourly, prune daily at 03:00 UTC.

- [ ] Step 1: Tests:
  - A sent email has the title, body and absolute link in the text part, and an HTML part where `<script>` in the title comes out escaped.
  - The footer links to `/notifications/preferences`.
  - Missing, inactive, unverified and non-member users end up `skipped` with `error_code` set.
  - The console sender (`delivers_email=False`) gives `skipped/no_transport`.
  - A send exception gives `pending` with backoff (1, 5, 15, 60 minutes), and the fifth failure gives `failed`.
  - A 21st immediate email in an hour is demoted to `digest`.
  - Two concurrent claims never return the same row (on Postgres; on SQLite, sequential).
  - `kick_after_commit` enqueues once on commit and not on rollback.
  - The tasks are registered on `QUEUE`, and the beat schedule entries exist.
  - Use the framework `captured_mail` fake.
- [ ] Step 2: FAIL. Step 3: Implement. Step 4: PASS.
- [ ] Step 5: Commit `feat(notifications): email delivery worker (#401)`.

### Task 7: Digest, prune, deletion cleanup

**Files:**
- Create: `sm_notifications/delivery/digest.py`, `sm_notifications/core/retention.py`, `sm_notifications/core/teardown.py`, `tests/delivery/test_digest.py`, `tests/core/{test_retention.py,test_teardown.py}`
- Modify: `tasks.py`, `module.py` (`register_event_handlers`: subscribe `UserDeleted` from `simple_module_core.user_events`, and `TenantDeleted`)

**Interfaces:**
- Produces:
  - `digest.run_digest(runtime, db, now) -> int` (the number of emails sent).
  - `retention.prune(db, now, retention_days) -> int`.
  - `teardown.on_user_deleted(event)` and `on_tenant_deleted(event)`.

- [ ] Step 1: Tests:
  - A user in `daily` mode with 3 `digest` rows gets nothing if their last digest is under 24 h old.
  - At `digest_hour_utc` with the 24 h window passed, they get one email listing 3 items, and the rows become `sent` and `last_digest_at` is set.
  - 60 rows give 50 listed plus "and 10 more", and all 60 are marked sent.
  - A user who switched to `off` gets the digest rows marked `skipped`.
  - Prune deletes rows older than 90 days and keeps newer ones.
  - `UserDeleted` removes all of that user's rows in every table; `TenantDeleted` removes the tenant's rows.
- [ ] Step 2: FAIL. Step 3: Implement. Step 4: PASS.
- [ ] Step 5: Commit `feat(notifications): digest, retention and deletion cleanup (#401)`.

### Task 8: Frontend pages and bell

**Files:**
- Create:
  - `sm_notifications/pages/Notifications/Inbox.tsx` and `Preferences.tsx`. Match the page-name convention used by `inertia.render` in workflows; adjust the path if pages are flat.
  - `sm_notifications/ui/components/{NotificationList.tsx,NotificationItem.tsx,PreferencesGrid.tsx,NotificationsBell.tsx}`, `ui/hooks/{useNotificationsLive.ts,useMarkRead.ts}`, `ui/utils/{api.ts,types.ts}`
  - Tests: `ui/Inbox.test.tsx`, `ui/Preferences.test.tsx`, `ui/NotificationsBell.test.tsx`
- Modify: `index.ts` (export `NotificationsBell` and `NOTIFICATIONS_MODULE_NAMESPACE`), `locales/en.json` and `de.json`, `package.json` (peer `@simple-module-py/realtime`)

**Interfaces:**
- Consumes: the T4 and T5 endpoints and props; `useRealtime` from `@simple-module-py/realtime`; `csrfToken` from shared props.
- Produces:
  - **Inbox:** an All/Unread tab, a list (title, body, relative time, an unread dot), click → POST read then `router.visit(link)` if a link is set, "Mark all read", "Load more", an empty state, and the heading shows the unread count.
  - **Preferences:** an email mode radio (immediate, daily, off; disabled with a hint when `email_available=false`) and a grid with a row per kind (the label from `label_key`, falling back to the key) and a checkbox per channel. Save → PUT → toast.
  - **Bell:** an icon button with a badge (99+), linking to `/notifications`.

- [ ] Step 1: vitest:
  - The Inbox renders items; clicking marks read and visits the link; the unread filter changes the query; the empty state.
  - Preferences saves the right payload and shows the 422 error.
  - The bell shows `99+`.
  - A realtime notice triggers a reload of `notifications` only (mock `useRealtime`).
  - German renders.
- [ ] Step 2: FAIL. Step 3: Implement. Step 4: `npx vitest run modules/notifications`, `make typecheck`, `npx biome check modules/notifications` and `uv run python scripts/check_locales.py` all pass.
- [ ] Step 5: Commit `feat(notifications): inbox, preferences and bell UI (#401)`.

### Task 9: Host demo, e2e, docs

**Files:**
- Modify: `host/demo_workflows.py` (register kind `demo.approval_requested`; a `notify` step that notifies the initiator with a link to the run page), `host/tests/` (demo test), `AGENTS.md` (the module list becomes ten…, plus the per-module invariants pointer), `.agents/rules/per-module-invariants.md` (a notifications section: `notify()` never commits, the link rules, recipients are user ids, the delivery row is the outbox), `README.md` (module table), `CHANGELOG.md` (unreleased "Added" entry)
- Create: `tests/e2e/notifications.spec.ts`, `modules/notifications/docs/{index.md,usage.md,operations.md}`; complete `modules/notifications/README.md`

- [ ] Step 1: e2e: start the demo workflow, open `/notifications`, see the entry with an unread count of 1, click it to land on the run page, return to the inbox and find it read, then toggle email off on preferences and see it persist after a reload.
- [ ] Step 2: Write the docs:
  - usage: `register_kind`, `notify`, the link rules, the test fake;
  - operations: the queue, the beat, settings, the Makefile worker, mail transport, retention.
- [ ] Step 3: Run `make lint`; it passes.
- [ ] Step 4: Commit `docs(notifications): usage, operations, host demo and e2e (#401)`.

## Ordering

T1 → T2 → T3 → (T4 ∥ T6, disjoint files) → T5 → T7 → T8 → T9. T6 and T7 are marked hard.
