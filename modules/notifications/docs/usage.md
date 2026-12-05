# Using notifications

## Register a kind at import time

```python
from sm_notifications.contracts import NotificationKind, register_kind

register_kind(NotificationKind(key="orders.shipped", label_key="orders.kinds.shipped"))
```

Register at **import time** (module import or its register hook), never in
`on_startup`. A Celery worker never runs the web app's startup, so it only knows
the kinds its imports registered. A kind the worker does not know is treated as
digestible and is capped to the digest past 20 emails an hour.

`label_key` is a locale key the preferences page resolves. `default_channels`
(both channels by default) is the starting preference. `digestible=False` marks
a kind that is always sent immediately and bypasses the hourly cap; it still
respects a user's "no email".

## Notify

```python
from sm_notifications.contracts import notify

await notify(
    db,
    recipients=[user_id],
    kind="orders.shipped",
    title="Order 1042 shipped",
    body="It left the warehouse today.",
    link="/orders/1042",
    dedupe_key="order-1042-shipped",
)
```

- **`notify()` never commits.** It writes the inbox and delivery rows in the
  caller's transaction. The email and the live update go out after the caller's
  commit; on a rollback nothing is sent.
- **Recipients are user ids** (1-255 characters), at most 500 per call. A UUID-shaped
  id is stored in its canonical form (lowercase, hyphenated), the one the inbox matches. A
  recipient with the `in_app` channel off for the kind gets nothing, email
  included: the preferences page greys out a kind's email box while its in-app
  box is off, and the API stores `email=false` for it.
- **Limits**: a title of 1-200 characters and a body of at most 2000, neither
  with a NUL character; a `dedupe_key` of at most 128. A breach is `ValueError`.
- **`dedupe_key`**: a recipient who already has a notification with the key is
  skipped, also when a concurrent call wrote it first (the insert runs in a
  savepoint and is retried once without that recipient).
- **Kind keys** are `<module>.<name>`, at most 64 characters; `register_kind`
  refuses anything else with `ValueError`.
- It returns the ids created.

## Link rules

A link is a relative path (`/orders/1042`) or an absolute URL on the same
origin (the host's public origin from its settings). Anything else is refused
with `ValueError`, as is a query string or a fragment (`#token=...`) that
carries one of the keys `token`, `t`, `code`, `otp`, `key`, `sig` or
`signature`: the link ends up in an email.

A Celery worker process or a workflow step runs without a live app, so no public
origin is installed there and an absolute link is refused: pass a relative path.

## Testing

The `captured_notifications` pytest fixture (a `pytest11` plugin of this
package) records every notification `notify()` creates; the rows are still
written.

```python
def test_ships(captured_notifications, ...):
    ...
    assert captured_notifications.for_user(user_id)[0].kind == "orders.shipped"
```

A suite that calls `notify()` with eager Celery should capture the tasks, as
this module's `tests/conftest.py` does with `captured_tasks`: `notify()` kicks
`notifications.deliver` on commit, and eager mode would run it for real.

## Without a worker

With `SM_BG_TASKS_TASK_ALWAYS_EAGER=true` delivery runs in the web process,
through the live app, on a background thread, kicked by each `notify()` commit.
Nothing runs beat in that mode: a failed send is retried only on a later kick,
and the daily digest and the retention prune never run (see
[operations](operations.md)). The host's `demo.approval`
workflow (`host/demo_workflows.py`) is a complete example: it registers a kind
at import and notifies the run's initiator with a link to the run page.
