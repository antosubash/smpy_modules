# Operating notifications

## Queue and tasks

Everything runs on the Celery queue `notifications`:

| Task | When |
| --- | --- |
| `notifications.deliver` | Kicked after a `notify()` commit or an admin retry, and swept every 60 s by beat (a queued sweep expires after 55 s) |
| `notifications.digest` | At the top of every hour (`crontab(minute=0)`) |
| `notifications.prune` | Daily at 03:00 UTC |

`make worker` serves the canonical queue list in `scripts/worker_queues.py`
(including `notifications`).
A production worker must serve `notifications`, and a **beat** process must run
with a queue subset that includes `notifications`: the digest and prune entries
live in `tasks.BEAT_SCHEDULE`, so a beat whose queue subset excludes it loses
them. Workers never build the web app; they resolve addresses through a
headless app.

Without a worker, set `SM_BG_TASKS_TASK_ALWAYS_EAGER=true`: a `notify()` commit
or an admin retry then runs delivery in the web process using the live app. There is no beat in
that mode, so a failed send is retried only when a later `notify()` or manual retry kicks
delivery again, and the digest and the prune never run. Use it for development
and demos, not production.

## Settings

Edited on the framework Settings screen, under the framework's own settings
permission. The module defines `notifications.view` (read-only access to the
admin delivery dashboard at `/admin/notifications/deliveries`) and
`notifications.manage` (retry failed deliveries; both are mapped to the `admin`
role by default).

| Setting | Default | Meaning |
| --- | --- | --- |
| `retention_days` | 90 | Days a notification is kept before the prune deletes it |
| `immediate_per_hour` | 20 | Immediate emails per user per hour; the rest fall to the digest (can be overridden per tenant via `scope="tenant"`, key `sm_notifications.immediate_per_hour`, integer `>= 1`; invalid or absent values fall back to the host default) |
| `digest_hour_utc` | 7 | Hour (UTC) the daily digest goes out |
| `email_enabled` | true | Kill switch for email |
| `push_enabled` | false | Kill switch for Web Push (VAPID) delivery |
| `vapid_public_key` | `""` | VAPID application server public key (base64url uncompressed P-256 point) |
| `vapid_private_key` | `""` | VAPID private key (base64url raw 32-byte P-256 scalar or PEM); stored encrypted under `secret_key` |
| `vapid_subject` | `""` | VAPID contact URI (`mailto:...` or `https://...`) |

`email_enabled = false` is a kill switch, not a pause: queued deliveries and
digest rows are skipped with `email_disabled` and are not sent when it is turned
on again. The inbox keeps working.

## Email delivery

Mail goes through the framework mail module's transport, so configure that
(SMTP) for the host. A user's address is resolved at send time. A delivery row is
claimed with a 10 minute lease; a batch stops before the lease runs out, and a
lost lease is retried by the next sweep. A database or directory error that is no
send's failure hands the batch's unsent rows back due now with their attempt
refunded, so they do not age into `failed`. Only non-digestible kinds bypass the
hourly cap. The recipient's preferences are read again at send time: a row whose
recipient has since set email to "off", or turned the kind's email or in-app
channel off, is skipped with `email_off`, so a queued or retrying row stops.

When the host configures an HTTPS `public_base_url` (RFC 8058 §3.1) and has a
`secret_key` available, each outgoing email carries RFC 8058 `List-Unsubscribe`
and `List-Unsubscribe-Post: List-Unsubscribe=One-Click` headers pointing at
`/notifications/unsubscribe/{token}` (single-notification emails opt out of that
notification kind; daily digests opt out of all notification emails). If
`public_base_url` is unset, non-HTTPS, or malformed, no host signing secret
is available, or the resulting URL exceeds SMTP's 998-byte header line limit,
both headers are omitted while normal delivery continues. Tokens
are signed with an HMAC-SHA256 subkey derived at runtime from the host's
`secret_key` (the derived subkey is never persisted), verify against retired
keys in `SM_SECRET_KEY_PREVIOUS` during rotation, expire after 14 days, and do
not log the user in or set session cookies. `GET` renders a confirmation form
without mutating state; `POST` applies the opt-out without CSRF or auth (and is
a no-op for deleted recipients or removed tenant members). Mailbox providers
that honour RFC 8058 (§4) additionally require outbound mail to carry a valid
DKIM signature covering both `List-Unsubscribe` and `List-Unsubscribe-Post`
headers in your SMTP / relay configuration.

## Web Push delivery (VAPID)

When `push_enabled = true` and `vapid_public_key`, `vapid_private_key` (sealed as
`enc:v2:` under the host's `secret_key` and supported by
`scripts/reencrypt_secrets.py`), and `vapid_subject` are configured,
`notify()` also enqueues `channel="push"` rows on the existing `notifications`
delivery queue for recipients who have push enabled for that kind and at least one
active device subscription (`POST /api/notifications/push/subscriptions`). The
module serves a push service worker at `/notifications/sw.js` (with
`Service-Worker-Allowed: /`) that `PushDeviceControl` registers on demand.

Push delivery uses the same `immediate_per_hour` setting (counted independently
per channel, per-tenant overridable) and live preference check (`push_off`), skips
over-cap rows with `cap_exceeded`, encrypts payloads per RFC 8291 (`aes128gcm`)
with RFC 8292 VAPID ES256 headers, rejects non-HTTPS or private/loopback endpoints
(including DNS rebinding checks at send time), automatically prunes stale
subscriptions on HTTP `404`/`410`, and retries transient `429`/`5xx`/timeout
errors with the existing 1/5/15/60 minute backoff. Because each notification has
one `push` delivery row, a row is marked `sent` once at least one active
subscription accepts it (and stale subscriptions are still pruned on that pass).

## Digest

A user in "once a day" mode gets one email per window, starting at
`digest_hour_utc`. Rows older than 24 hours go out at any hour, so a changed
setting or a missed hour does not strand them.

## Retention

The daily prune (03:00 UTC) deletes notifications older than `retention_days`
with their delivery rows, in batches.
