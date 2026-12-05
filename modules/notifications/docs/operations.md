# Operating notifications

## Queue and tasks

Everything runs on the Celery queue `notifications`:

| Task | When |
| --- | --- |
| `notifications.deliver` | Kicked after a `notify()` commit, and swept every 60 s by beat (a queued sweep expires after 55 s) |
| `notifications.digest` | Hourly |
| `notifications.prune` | Daily at 03:00 UTC |

`make worker` serves `images,newsletter,events,search,workflows,notifications,celery`.
A production worker must serve `notifications`, and a **beat** process must run
with a queue subset that includes `notifications`: the prune entry lives in
`tasks.BEAT_SCHEDULE`, so a beat whose queue subset excludes it loses the
prune. Workers never build the web app; they resolve addresses through a
headless app. Without a worker, set `SM_BG_TASKS_TASK_ALWAYS_EAGER=true`: delivery
then runs in the web process using the live app.

## Settings

Edited on the framework Settings screen (permission `notifications.manage`,
mapped to the admin role):

| Setting | Default | Meaning |
| --- | --- | --- |
| `retention_days` | 90 | Days a notification is kept before the prune deletes it |
| `immediate_per_hour` | 20 | Immediate emails per user per hour; the rest fall to the digest |
| `digest_hour_utc` | 7 | Hour (UTC) the daily digest goes out |
| `email_enabled` | true | Kill switch for email |

`email_enabled = false` is a kill switch, not a pause: queued deliveries and
digest rows are skipped with `email_disabled` and are not sent when it is turned
on again. The inbox keeps working.

## Email delivery

Mail goes through the framework mail module's transport, so configure that
(SMTP) for the host. A user's address is resolved at send time. A delivery row is
claimed with a 10 minute lease; a batch stops before the lease runs out, and a
lost lease is retried by the next sweep. Only non-digestible kinds bypass the
hourly cap.

## Digest

A user in "once a day" mode gets one email per window, starting at
`digest_hour_utc`. Rows older than 24 hours go out at any hour, so a changed
setting or a missed hour does not strand them.

## Retention

The daily prune (03:00 UTC) deletes notifications older than `retention_days`
with their delivery rows, in batches.
