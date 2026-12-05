# Notifications module design (#401)

## Goal and scope

Give every module one way to tell a signed-in user that something happened.
The caller passes a recipient, a kind and a link. The user gets an in-app
inbox entry, and an email if their preferences allow it, either right away or
in a daily digest.

**In (v1):**
- A new distributable module `modules/notifications` (`simple_module_notifications`, package `sm_notifications`).
- The `notify()` contract.
- Kind registration.
- The in-app inbox (page and API).
- Per-user preferences (channel per kind, and an email mode of immediate, daily digest or off).
- An email channel with a daily digest.
- Retention pruning and cleanup when a user or tenant is deleted.
- A `captured_notifications` pytest fake.
- English and German.
- A host demo: the `demo.approval` workflow notifies its initiator.
- A live unread count over `realtime`. This branch is stacked on #560 (realtime); see "Live updates" below.

**Out (follow-up issues, filed when this PR opens):**
- Slack and webhook channels, which pair with #402 outbound webhooks and need the SSRF guardrails.
- The web-push (VAPID) channel from the second issue comment.
- A topbar bell and a sidebar badge: the framework has no topbar actions slot and no `MenuItem` badge, so this is an upstream issue (below).
- One-click unsubscribe links in emails.
- An admin delivery dashboard.
- Adopters in other modules, one issue each: workflows approval requested, records form submitted, images and newsletter imports finished, billing payment failed, ai quota nearly used. Each needs an event or a call site in that module, and four workflows PRs are open now.

## Approach

The module owns its own tables and its own delivery loop:
- `notify()` writes the inbox rows, plus an email delivery row per recipient, in the caller's transaction, and never commits.
- An on-commit kick and a one-minute beat sweep send the pending email rows from the `notifications` Celery queue.
- The delivery table is the outbox. Its unique `(notification_id, channel)` key makes the sending idempotent.

Rejected alternatives:
- **Framework durable outbox (`publish_durable`) per notification.** Handlers run with `app=None`, so they have no user directory to resolve an email from. We would still need our own state for the digest and rate limiting, and two queues for one job.
- **The framework `settings` USER scope for preferences.** It is key/value only, with no per-kind × channel matrix, and it can't be queried in bulk for a digest run.
- **Putting the module in the framework.** The issue comment settles this: it lives here. A `Notifier` protocol moves to core only if a cross-module need shows up.

## Design

### Contracts (`sm_notifications.contracts`, covered by pyright)

```python
@dataclass(frozen=True)
class NotificationKind:
    key: str                   # "<module>.<name>", e.g. "workflows.approval_requested"
    label_key: str             # i18n key in the producing module's namespace
    default_channels: frozenset[Channel] = frozenset({"in_app", "email"})
    digestible: bool = True    # False = always immediate (still respects "off")

def register_kind(kind: NotificationKind) -> None    # at import or in on_startup; idempotent for an equal kind, raises on a conflicting one

async def notify(
    db: AsyncSession, *, recipients: Sequence[str], kind: str,
    title: str, body: str | None = None, link: str | None = None,
    dedupe_key: str | None = None,
) -> list[uuid.UUID]
```

- `notify()` binds to the current tenant (`MultiTenantMixin`), so it needs a bound tenant and raises `TenantUnbound` otherwise.
- It accepts at most 500 recipients. The user ids are strings, as everywhere in the framework.
- An unknown kind raises.
- `title` holds up to 200 characters and `body` up to 2000. Both are plain text, already rendered by the caller, and never treated as HTML.
- `link` is checked:
  - It must be a path that starts with `/` (not `//`), or an absolute URL whose origin equals `public_origin()`.
  - Its query keys must not include `token`, `t`, `code`, `otp`, `key`, `sig` or `signature`, so no secrets end up in notification history.
  - Anything else raises `ValueError`.
- `dedupe_key` makes a repeat call for the same user a no-op, by a unique `(tenant, user, dedupe_key)` key.
- Contracts also export `Channel = Literal["in_app", "email"]` and `unread_count(db, user_id)`.

### Data model (all `MultiTenantMixin`, migration with `branch_labels=("notifications",)`)

| Table | Columns | Keys and indexes |
|---|---|---|
| `notifications_notification` | id uuid, user_id, kind, title, body, link, created_at, read_at, dedupe_key | ix (tenant, user_id, read_at, created_at); uq (tenant, user_id, dedupe_key) |
| `notifications_delivery` | id, notification_id, user_id, channel, status (`pending`, `digest`, `sent`, `skipped`, `failed`), attempts, next_attempt_at, sent_at, error_code | uq (notification_id, channel); ix (status, next_attempt_at) |
| `notifications_preference` | user_id, kind, channel, enabled | uq (tenant, user_id, kind, channel); a missing row means the kind's default |
| `notifications_user_settings` | user_id, email_mode (`immediate`, `daily`, `off`), last_digest_at | uq (tenant, user_id) |

### Delivery

- `notify()` creates an email delivery row only when email is enabled for that kind and user:
  - status `digest` when the mode is `daily` and the kind is digestible;
  - `pending` otherwise.
- `notifications.deliver` (Celery, queue `notifications`) is kicked on commit and swept every minute by beat. It handles each tenant under `tenant_scope`:
  1. Claim up to the batch budget (200 per tick).
  2. Resolve the recipients' email addresses through the user directory, using the events module's headless worker app pattern (`reminders/worker_app.py`; copied and added to a parity family).
  3. Drop missing, inactive and unverified users, and non-members of the tenant, as `skipped`.
  4. Send with `resolve_mail_sender`, wrapped in `wait_for(timeout)`.
- Failed sends retry with backoff, up to 5 attempts, then become `failed`.
- A console mail sender, meaning no transport is configured, marks rows `skipped`, so nothing piles up.
- Each user gets at most 20 immediate emails per hour. Rows past the cap fall to `digest`.
- `notifications.digest` runs hourly by beat. For each user whose `digest` rows are older than 24 h, or whose 24 h window has passed since `last_digest_at`, it sends one email listing up to 50 items and marks them `sent`.
- Email bodies:
  - The text part is the title, the body and an absolute link.
  - The HTML part is the same content passed through `html.escape`, with no raw HTML from callers.
  - The footer links to the preferences page.
  - The email chrome is in English and German. The locale is the host's default, because users have no stored locale.
- `notifications.prune` runs daily. It deletes notifications older than `retention_days` (default 90) and their delivery rows.
- Handlers for the framework events `UserDeleted` and `TenantDeleted` delete that user's or tenant's rows.

### Web

Every route is open to any signed-in session user and has no permission gate. Each query filters on `user_id == the principal's user id` inside the bound tenant, so another user's id answers 404. Token and service principals get 403.

| Route | What it does |
|---|---|
| `GET /notifications` (Inertia `Notifications/Inbox`) | Paginated list with an All/Unread filter; clicking an entry marks it read and follows its link; "Mark all read" |
| `GET /notifications/preferences` (Inertia `Notifications/Preferences`) | Email mode, plus a kind × channel toggle grid grouped by module |
| `GET /api/notifications?unread=&cursor=` | Inbox list (JSON) |
| `GET /api/notifications/unread-count` | Unread count |
| `POST /api/notifications/{id}/read` | Mark one read (CSRF) |
| `POST /api/notifications/read-all` | Mark all read (CSRF) |
| `GET /api/notifications/preferences` | Read preferences |
| `PUT /api/notifications/preferences` | Save preferences (CSRF) |

- The sidebar gets a "Notifications" entry (`requires_auth`, no permission).
- A shared Inertia prop `notifications: {unread: n}` comes from one indexed `COUNT` capped at 99, and is skipped for token principals. The inbox heading shows it, and the bell will use it later.
- `NotificationsBell` is exported from `@simple-module-py/notifications` but not mounted until the upstream slot exists.
- Module settings are DB-backed and appear on the framework Settings screen: `retention_days`, `immediate_per_hour` (20), `digest_hour_utc` (7) and `email_enabled` (true).
- Permission `notifications.manage` is mapped to admin and gates only the module settings.

### Live updates (stacked on #560 realtime)

- The module registers a realtime channel, `ChannelSpec(name="notifications", authorize=...)`. Its `authorize` lets a stream subscribe only with `key == principal.user_id`, so nobody can listen to another user's channel.
- After the commit (`register_on_commit`), `notify()` and the mark-read endpoints call `broadcast("notifications", key=user_id, only=["notifications"])`. A worker uses `broadcast_sync`.
- The Inbox page and the `NotificationsBell` component use `useRealtime({channel: "notifications", key: userId, only: ["notifications"]})`, so the unread count and the list refresh without a page reload.
- `simple_module_realtime` is a hard dependency, with floor `0.0.21` (`# floor:` comment: realtime first ships in 0.0.21), in both the Python and the npm package. A broadcast with no active hub is a no-op, so tests and Redis-less hosts still work.

### Host demo

The `demo.approval` workflow gets a `notify` step. It sends its initiator `demo.approval_requested`, linking to the run page. This gives QA a real end-to-end flow: start the run, the inbox entry appears, an email arrives in local Mailpit, and changing a preference changes what arrives.

## Decisions made (override any at approval)

1. **Scope:** in-app and email, with a daily digest, in v1. Webhook, Slack, web push, realtime and the adopters become follow-up issues.
2. **No topbar bell in v1.** I'll file an upstream issue in `simple_module_python` for a topbar actions slot and a `MenuItem` badge. Mounting a floating bell from the host would work around a framework gap, which the workflow rules say to avoid.
3. **Recipients are user ids only**, never raw email addresses. Records' `notify_to` raw-address emails stay as they are.
4. **Callers pass already-rendered plain text**, not i18n keys. The producing module knows the context; users have no stored locale.
5. **Email lookup in the worker uses the events headless-app pattern.** I'll also file an upstream issue asking for a user directory that workers can reach without building an app.
6. **Email defaults to immediate.** The digest is opt-in per user. Kinds with `digestible=False` always go out immediately.
7. **Retention is 90 days** and configurable.
8. **Realtime is a hard dependency.** A frontend import can't be optional, and a dropped broadcast is harmless.
9. Lockstep version `0.0.20`, framework floor `0.0.52`. The module sets `i18n_audience="admin"` because every page needs a sign-in.

## Testing

- **pytest** covers:
  - the `notify()` validation: links, secret query keys, limits, an unknown kind, dedupe and tenant binding;
  - preference resolution and the delivery state machine: claim, send, retry, cap to digest, console sender skipped, skipping non-members and unverified users;
  - digest batching, prune, and the `UserDeleted` and `TenantDeleted` cleanup;
  - API ownership (IDOR tests: user B can't read or mark A's rows), CSRF, the token-principal refusal and the shared prop;
  - the `captured_notifications` fixture;
  - the Postgres bucket (`core`).
- **vitest** covers the Inbox and Preferences pages and the i18n keys.
- **e2e:** `notifications.spec.ts` starts the demo workflow, sees the inbox entry, marks it read and toggles a preference.
- **Browser QA** runs the real flow with Mailpit: the immediate email, then the daily mode with the digest task triggered by hand.

## Risks

- **The headless worker app is heavy.** If copying it pulls in too much, the fallback is to resolve email addresses in the web process at `notify()` time when an app is present, and store them on the delivery row.
- **File sizes.** The 300-line cap means splitting the delivery code into `delivery/claim.py`, `send.py`, `digest.py` and `message.py` from the start.
- **Stacking.** The PR targets `feat/issue-514-realtime`. My branch carries a merge of `origin/main` into realtime, because #565 conflicted in CHANGELOG, `test_menu_labels` and `uv.lock`; that merge is not pushed to #560. #560 needs the same merge, and a fresh `/ship`, before it lands.
- **Migration head.** The open workflows PRs may add revisions, and the merge order could then need an `alembic merge heads` revision.
