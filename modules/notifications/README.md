# simple_module_notifications

In-app notifications and email delivery for SimpleModule hosts. Other modules
raise a notification for a user; the module stores it in an inbox, delivers it
by email according to each user's preferences, and can batch emails into a
daily digest. This release is the module scaffold; the inbox, preferences and
delivery arrive in the following changes.

## Install

```bash
pip install simple_module_notifications
```

The package registers itself through the `simple_module` entry point, so a host
that installs it discovers it on the next start. It depends on
`simple_module_realtime` and the background-tasks module (queue
`notifications`). Run `make migrate` after installing.

## Usage

The sidebar shows a "Notifications" entry at `/notifications` for every
signed-in user. Module settings are stored in the database and edited on the
framework Settings screen: `retention_days` (90), `immediate_per_hour` (20),
`digest_hour_utc` (7) and `email_enabled` (true). The permission
`notifications.manage`, mapped to the admin role, gates only those settings.
