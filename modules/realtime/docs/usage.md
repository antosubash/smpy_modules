# Using Realtime

Realtime sends tenant-scoped invalidation notices to signed-in browser
sessions. A notice names a channel, an optional resource key, an event and
Inertia prop names. Load the data through your existing authorized page
handler. Keep sensitive data out of channel keys and event fields.

## Register a channel

Call `register_channel(app, ChannelSpec(...))` during your module's startup.
For a channel that every holder of a permission can subscribe to, supply the
channel name and permission. For resource-specific access, also supply an async
`authorize(request, principal, key)` callback. This example uses a notes
module's existing model, permission and `ResourcePolicy`.

```python
from uuid import UUID

from fastapi import FastAPI, Request
from simple_module_core.access.resources import ResourcePolicy, ResourcePrincipal
from sqlmodel import col, select

from sm_realtime.contracts import ChannelSpec, register_channel

from .access import NOTE_POLICY, PERM_VIEW_NOTES
from .models import Note

CHANNEL_NOTES = "notes.note"
note_policy: ResourcePolicy = NOTE_POLICY


async def authorize_note(request: Request, principal: ResourcePrincipal, key: str | None) -> bool:
    if key is None:
        return False
    try:
        note_id = UUID(key)
    except ValueError:
        return False

    stmt = select(Note).where(col(Note.id) == note_id)
    authorized = note_policy.filter(principal, "view", stmt)
    async with request.app.state.sm.db.session_factory() as db:
        return (await db.execute(authorized)).scalar_one_or_none() is not None


def register_note_channel(app: FastAPI) -> None:
    register_channel(app, ChannelSpec(CHANNEL_NOTES, PERM_VIEW_NOTES, authorize_note))
```

Pass each topic as a separate `c` query parameter to `GET /realtime/stream`,
for example `?c=notes.note:3f2b8c1e-5d4a-4e7b-9c61-2a8d0f4b7e95&c=notes.list`,
where the key is the ID of a note the user may view. The stream considers the
first 32 distinct, syntactically valid topics for authorization. Channel
names start with a lowercase ASCII letter and contain up to 64 characters
from `a-z`, `0-9`, `_`, `.` and `-`. Keys contain 1–128 characters from
`A-Z`, `a-z`, `0-9`, `_`, `.`, `:` and `-`.

The stream checks the permission before calling the callback. Deny a missing
key on keyed channels so a subscriber cannot bypass the resource filter by
requesting the whole channel. Keep the equivalent authorization on the
Inertia page and on mutation endpoints. If no requested topics are approved
(for example, missing `c`, invalid names, or all topics denied), the endpoint
returns a bodyless `204 No Content` with `Cache-Control: no-store` without
allocating a stream or consuming a cap slot; if no topic is approved because
an authorizer raised an exception, it returns a retryable `503`. The stream
endpoint also supports `HEAD` with the same authentication and topic
authorization checks (`401`, `403`, `204`, `503`, or `200`, without opening a stream)
so clients can classify closed connections without re-consuming cap slots;
`ChannelSpec.authorize` callbacks run for both `GET` and `HEAD` and should
not depend on `request.method == "GET"` or SSE-only headers.

## Publish after committing

With a SimpleModule request session, register the event with `db.on_commit`
after making and staging your database change. The request's transaction
finalizer runs the callback after a successful commit. Capture identifiers
before committing so the callback can work without reloading ORM objects.
The example uses the channel defined above.

```python
from functools import partial

from sm_realtime.contracts import broadcast


def invalidate_note_after_commit(db, note_id, tenant_id):
    db.on_commit(
        partial(
            broadcast,
            CHANNEL_NOTES,
            key=str(note_id),
            event="updated",
            only=("note",),
            tenant_id=tenant_id,
        )
    )
```

Pass a trusted tenant ID, or use the tenant already bound by the framework.
When the hub is active, an unbound multi-tenant publish raises
`TenantUnbound`. By default, `to_others=True` excludes the originating stream
when the mutation carries
its stream ID. Pass `to_others=False` to include that stream, as the diagnostics
page does. If the web hub is inactive, `broadcast` returns immediately.

In a synchronous Celery task, use `broadcast_sync` after the write commits.
Pass the tenant ID from the trusted job context. Workers publish through the
host's Redis configuration.

```python
from celery import shared_task

from sm_realtime.contracts import broadcast_sync


@shared_task
def refresh_note(note_id: str, tenant_id: str) -> None:
    refresh_note_and_commit(note_id, tenant_id)
    broadcast_sync(CHANNEL_NOTES, key=note_id, only=("note",), tenant_id=tenant_id)
```

`refresh_note_and_commit` stands for the task's database write.
`broadcast_sync` raises `TenantUnbound` for an unbound multi-tenant publish.
In a worker it returns `True` when the Redis publish completes. With an active
hub, as in an eager task in the web process, it returns `True` after handing
off the message for local delivery. That path reaches only the current web
process. Delivery is best effort in both cases.

## Subscribe on an Inertia page

```tsx
import { useRealtime } from '@simple-module-py/realtime';

export default function NotePage({ note }: { note: { id: string; title: string } }) {
  useRealtime({ channel: 'notes.note', key: note.id, only: ['note'] });
  return <h1>{note.title}</h1>;
}
```

The hook shares one EventSource per tab and returns `{ status }`. The stream
URL carries a digest of the current tenant, so switching tenants reconnects. When
enabled for the signed-in session, it requests the specified topic and
coalesces received invalidations into Inertia partial reloads. If all active
subscriptions have syntactically invalid topics, no `EventSource` is opened.
When an `EventSource` closes with an error, the manager sends a same-origin
`HEAD` probe to the stream URL: a `401` (signed out) or `204` (no authorized
topics for the current topic set) pauses retries in `closed` state instead of
reconnecting in a loop, and resumes automatically on the next Inertia
navigation, bfcache `pageshow`, new subscription, or (for `204`) when a
subscription change alters the effective topic URL. A notice with
a nonempty `only` list supplies the props for that reload. Otherwise the hook
uses its own `only` list. Restoring a page from browser history (Inertia Back/Forward
navigation or a bfcache `pageshow` event with `persisted: true`) also queues a
throttled partial reload of active subscriptions' `only` props so cached history
entries do not stay stale. Supply the `note` prop
as a callable on the server if you want to skip its computation when a
partial reload requests other props.

The server resolves the tenant from the request and ignores the URL's `t`
parameter.

Inertia visits get the stream header automatically. For a same-origin
mutation using `fetch`, merge `realtimeHeaders()` with the request's other
headers. It returns an empty object until the stream has an ID. Continue to
send the route's CSRF token.

```ts
import { realtimeHeaders } from '@simple-module-py/realtime';

await fetch(`/api/notes/${noteId}`, {
  method: 'PATCH',
  headers: {
    ...realtimeHeaders(),
    'Content-Type': 'application/json',
    'X-CSRF-Token': csrfToken,
  },
  body: JSON.stringify({ title }),
});
```

## Assert broadcasts in tests

Wrap the action and its commit in `capture_broadcasts()`. It captures async
`broadcast()` calls without an SSE connection or a Redis server.

Use a framework request session in the test. Finalize it with
`finalize_session` to run the queued callbacks.

```python
from simple_module_db import finalize_session

from sm_realtime.contracts.testing import capture_broadcasts


async def test_note_invalidation(db, note, tenant_id):
    with capture_broadcasts() as captured:
        note.title = "Updated title"
        db.add(note)
        invalidate_note_after_commit(db, note.id, tenant_id)
        await finalize_session(db)

    (message,) = captured.for_channel(CHANNEL_NOTES)
    assert message.key == str(note.id)
    assert message.tenant == tenant_id
    assert message.only == ("note",)
```

## Operations

- The default heartbeat is **15 seconds**. Set ingress and proxy idle timeouts
  above the configured heartbeat interval. The stream sends
  `X-Accel-Buffering: no` for proxies that honor it. Disable buffering on the
  SSE route wherever an intermediary still buffers the response.
- Streams expire after about **15 minutes** by default, with ±10% jitter. The
  client reconnects and queues a reload after expiry. On a main-thread server
  with a SIGTERM handler, Realtime schedules stream closure and calls the
  server's handler.
- Default concurrent stream caps are **5 per user, 500 per tenant and 20 per
  IP**, enforced independently in each web process. Enable
  `cross_replica_caps` in Settings (restart required) to enforce those limits
  across all web replicas using the framework's `semaphore` leases
  (`simple_module_core.runtime.leases`, namespaced by installation ID). Cross-replica
  coordination requires every replica to share the same lease backend — shared
  Redis (`SM_REDIS_URL`) or a shared database; separate SQLite databases or the
  in-process fallback cannot coordinate across replicas (independent of Redis
  pub/sub event delivery). It is off by default because it adds lease round
  trips on every stream connect, heartbeat and disconnect. Leases use a 3×
  heartbeat TTL, refresh on each heartbeat, release on disconnect, and close
  the stream with `bye` (`{"reason":"lease_lost"}`) if a lease expires or
  cannot be refreshed; backend unavailability during admission returns HTTP
  503 (`stream_limits_unavailable`) rather than HTTP 429 (`stream_limit_reached`).
  The `/admin/realtime/` admin diagnostics page reports the current tenant's
  counts in that process and the configured caps. Its test event counter is in
  memory per tenant and process, so compare counters using tabs routed to the
  same web process.
- Without `SM_REDIS_URL`, delivery stays in process. With it, web replicas
  exchange invalidations through Redis pub/sub and Celery workers can publish.
  The channel is `sm.realtime.<installation-id>`. A worker skips Redis
  publishing until it can resolve the installation ID.
  Redis pub/sub is lossy and has no replay. Keep the underlying page usable
  through normal reads and reloads. The Redis health check uses `probe=False`
  so broker availability does not gate liveness or readiness. Check Redis on
  demand from the diagnostics page. If the web process cannot resolve the
  installation ID at startup, it keeps delivery local until a restart.
- When the framework emits a session, grant or tenant membership invalidation,
  Realtime clears pending events for affected streams and marks them for
  closure. Across replicas the framework's cache-invalidation bus needs its own
  Redis transport, which `background_tasks` installs when `SM_REDIS_URL` is set
  and `broadcast_invalidations` is on (the default). Without it, a stream on
  another replica may stay open until its lifetime ends. The next connection
  is re-authorized.
- Each ASGI send has a **30-second** deadline by default, or
  `min(30, heartbeat_seconds, remaining_ttl)` when `cross_replica_caps` is
  enabled (with a 5-second per-send exception for terminal `bye` and response
  completion frames once `remaining_ttl` reaches zero, so `lease_lost`
  delivery is best-effort). An in-progress send can hold a cap slot beyond the
  stream's lifetime until the send returns or times out.
- The browser initializes its shared reload throttle from the
  `client_throttle_ms` setting (default 1000 ms). Reload the page to apply a
  settings change to a tab with active subscriptions.
