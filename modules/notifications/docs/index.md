# Notifications

`simple_module_notifications` gives a host an in-app inbox and email delivery.
A module calls `notify()` for a user; the module stores the notification,
delivers it by email according to that user's preferences, and can batch emails
into a daily digest.

- [Usage](usage.md): registering kinds, `notify()`, link rules, testing.
- [Operations](operations.md): the queue, beat, settings, mail, retention.

## Concepts

- **Kind**: a category a module registers once (`register_kind`). Users choose
  channels per kind on the preferences page.
- **Notification**: one row in the recipient's inbox (`/notifications`).
- **Delivery**: one email row per notification that should be mailed. It is the
  outbox: `notify()` writes it in the caller's transaction, a Celery task sends
  it after the commit.
- **Digest**: a user who picks "once a day" gets their digestible kinds as one
  summary email instead of one email each.

## Surfaces

The inbox at `/notifications`, the settings at `/notifications/preferences`,
and a JSON API under `/api/notifications` (list, mark read, preferences). Live
updates reach open tabs through `simple_module_realtime`. The
`NotificationsBell` component is exported from the module's frontend but is not
mounted anywhere yet: it waits for the framework's topbar slot
(simple_module_python#1395).
