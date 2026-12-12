# simple_module_notifications

In-app notifications and email delivery for SimpleModule hosts. Other modules
raise a notification for a user; the module stores it in an inbox, delivers it
by email according to each user's preferences, and can batch emails into a
daily digest.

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
signed-in user. When the host configures an HTTPS `public_base_url` and a
signing `secret_key`, notification emails carry RFC 8058 `List-Unsubscribe` /
`List-Unsubscribe-Post` headers backed by short-lived, single-purpose signed
links at `/notifications/unsubscribe/{token}` whenever the link fits SMTP's
header line limit (headers are omitted otherwise).
Module settings are stored in the database and edited on the
framework Settings screen: `retention_days` (90), `immediate_per_hour` (20; overridable per tenant via `scope="tenant"` key `sm_notifications.immediate_per_hour`, integer `>= 1`),
`digest_hour_utc` (7) and `email_enabled` (true). The permission
`notifications.manage` (mapped to the admin role) is registered but reserved:
nothing checks it yet, and the Settings screen uses the framework's own
permission.

Other modules call `notify()` from their own code; see the
[usage guide](docs/usage.md) for registering kinds, the link rules and the
`captured_notifications` test fixture, and [operations](docs/operations.md) for
the `notifications` queue, beat, settings and retention. The `NotificationsBell`
component is exported but not mounted until the framework topbar slot exists
(simple_module_python#1395). More in the [docs index](docs/index.md).
