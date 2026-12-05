# `realtime` module — SSE invalidation broadcasting (#514)

## Goal & scope

A new distributable module `modules/realtime/` (`simple_module_realtime`,
package `sm_realtime`, npm `@simple-module-py/realtime`). It lets any module tell
the browsers watching a resource that it changed. Each browser then does a
throttled Inertia partial reload (`router.reload({ only })`), so the new data
still goes through normal HTTP auth, `ResourcePolicy` and shared props.

**In:** the server hub (in-process fan-out and optional Redis pub/sub), the SSE
endpoint, the channel authorization registry, the Python publish API (web and
Celery worker), the React hook, a recording fake for tests, an admin diagnostics
page, docs, and every acceptance criterion in #514.

**Out (each becomes a follow-up issue):** switching existing polling to the hook
(records `ReindexStatus`, records import, billing checkout polling, images and
pagebuilder jobs), anonymous or public-page streams, cross-replica connection
caps, replaying missed events, and pushing raw props (`.live()` wire fields).

## Approach

- **Chosen: SSE, a hub the module owns, invalidation-only messages.** SSE uses
  plain HTTP, so it passes through ingress and `SM_TRUSTED_PROXY` with no
  WebSocket upgrade or sticky sessions. The framework's gzip already skips
  `text/event-stream`.
- Rejected **WebSockets**: they need an upgrade path through ingress and sticky
  sessions, and the issue rules them out.
- Rejected **reusing the framework `InvalidationBus` as the transport**: its wire
  format carries only a string `key`, it shares one Redis channel with every
  framework cache invalidation, its transport belongs to `background_tasks`, and
  Celery workers cannot publish on it. Realtime still **subscribes** to it, to
  notice session revocations and permission changes.
- Rejected **pushing prop payloads**: they would bypass per-recipient
  authorization (a hard rule in #514).

## Design

### Message (wire v1)

```json
{"v":1, "id":"<uuid7>", "tenant":"<tenant_id>", "channel":"records.type",
 "key":"42", "event":"updated", "only":["type"], "exclude":"<stream id>|null"}
```

- `channel` is a registered channel name.
- `key` is an optional resource id (a string).
- `event` is a free-form verb.
- `only` names the Inertia props to reload.
- No data ever travels in a message.

The SSE frame is `id: <id>`, `event: invalidate`, and
`data: {channel,key,event,only}`. The tenant and `exclude` fields never reach the
browser.

### Python publish API (`sm_realtime.contracts`)

```python
await broadcast(channel, *, key=None, event="updated", only=(), to_others=True,
                tenant_id=None)          # web: async, best-effort, never raises
broadcast_sync(channel, ...)             # Celery workers: sync, 1 s Redis timeout
register_channel(app, ChannelSpec(name, permission=None, authorize=None))
FakeBroadcaster / capture_broadcasts()   # recording fake for other modules' tests
```

- **Tenant.** An explicit `tenant_id` wins. Otherwise the bound
  `current_tenant_id` is used (a request, or a Celery `TenantTask`). Otherwise, in
  a single-tenant install, the install's default tenant is used. In a
  multi-tenant install with no tenant bound, the call raises `TenantUnbound`
  (fail closed). The hub prefixes every topic server-side as
  `<tenant>/<channel>/<key>`, and the client never names a tenant.
- **`to_others`.** A small pure-ASGI middleware copies the
  `X-SM-Realtime-Stream` request header into a contextvar, and the publish reads
  it into `exclude`. The stream that triggered the change is skipped.
- **After-commit.** The docs tell callers to publish from `db.on_commit`, so a
  rolled-back write never signals. A broadcast never raises into the caller: a
  failure is logged and dropped.

### Hub

- **One `RealtimeHub` per process** (`app.state.sm_realtime.hub`). It maps each
  topic to its set of local streams, and each stream has a bounded
  `asyncio.Queue` of 64 messages. When a queue overflows, the hub drops the
  messages and sends that stream one `resync`, and the client reloads all of its
  props.
- **No Redis** (single container, the default): the hub fans out in-process
  only.
- **Redis** (when `SM_REDIS_URL` is set):
  - The hub publishes to `sm.realtime.<installation_id>` and runs one subscriber
    task per web process, so two installs sharing a Redis don't cross-talk. The
    id is derived the way `background_tasks` names its invalidation channel.
  - Redis is best-effort and lossy. The subscriber reconnects with 1 s to 30 s
    backoff and drops its own `origin` messages, which were already delivered
    locally.
  - The `realtime.redis` health check is `probe=False`, so a blip never pulls a
    pod out of the load balancer.
- **Celery workers.** `broadcast_sync` publishes straight to Redis through a sync
  client: 1 s connect and socket timeouts, a lazy client per process, exceptions
  swallowed and logged. Under `TASK_ALWAYS_EAGER`, or when the call happens
  inside a web process, the local hub delivers instead. A worker with no Redis
  drops the message and logs at debug level.

### SSE endpoint `GET /realtime/stream?c=<channel>[:<key>]&c=…`

- **Gating.** The route is on the **view router**, so `GATE_PAGE` applies: no API
  tokens, signed-in session users only. Anonymous requests get 401. There is no
  CSRF check because it is a GET with no side effects. Responses set
  `Cache-Control: no-store` and `X-Accel-Buffering: no`.
- **Authorization.** Each requested topic is checked against its registered
  `ChannelSpec`:
  - `permission` uses `RequiresPermission` semantics through the request's
    resolved permissions.
  - `authorize(request, principal: ResourcePrincipal, key) -> bool` is an async
    callable in which a module applies its `ResourcePolicy`, for example a row
    load through `policy.filter`. Its DB session is opened and closed inside the
    callable, never held for the life of the stream.
  - Unknown or denied topics are **left out silently** and listed in the `hello`
    event. The page still works, and the response gives no oracle.
  - A stream can hold at most 32 topics.
- **Events.**
  - `hello` carries `{stream, granted, denied, heartbeat, max_age}`. Its stream id
    is a server-generated UUID.
  - `invalidate` is sent for each message.
  - A heartbeat comment `: ping` is sent every 15 s.
  - `bye` carries `reason` = `expired | revoked | shutdown`, and the stream then
    closes.
- **Lifetime and re-verification.**
  - Each stream has a max lifetime of 15 min ± 10% jitter. The browser then
    reconnects, which re-runs auth and channel authorization.
  - Realtime subscribes to the framework `InvalidationBus` channel
    `users.session_version`. A message keyed to a user closes that user's
    streams, and an unkeyed one closes every stream, with `bye revoked`.
  - It also subscribes to the `permissions` invalidation channel and closes the
    affected streams the same way, so a role change takes effect at the next
    connect.
- **Caps** are per replica, in-process counters: 5 per user, 500 per tenant and
  20 per IP (`request.client.host`, already rewritten by the trusted-proxy
  middleware). Over a cap, the request gets 429 with `Retry-After`.
- **Shutdown.** `on_shutdown` sets a hub-wide `closing` event. Every generator
  awaits a race between its queue, its heartbeat timer and that event, so open
  streams send `bye shutdown` and return immediately and uvicorn's graceful
  shutdown is never held. The Redis subscriber is cancelled after that.
- **Reconnect.** The stream reports a reconnect as `hello` with
  `reconnected: true` whenever `Last-Event-ID` is present. The client then reloads
  every prop it subscribes to, because nothing is replayed.

### Client (`@simple-module-py/realtime`)

```ts
useRealtime({ channel: 'records.type', key: id, only: ['type'],
              onEvent?, throttleMs = 1000 })
realtimeHeaders()   // { 'X-SM-Realtime-Stream': id } for fetch() callers
```

- **One `EventSource` per tab**, shared through a module-level manager. Hooks
  register their topics. When the set of topics changes, the manager reconnects
  after a 250 ms debounce. It closes when no hooks remain or the user signs out.
- **Gating.** It reads the shared prop `realtime: {enabled, url}`, which is
  present only for signed-in session users while the module is enabled. With no
  prop it does nothing, so it is safe on public pages.
- **Reloads.** It merges the `only` keys of the events that arrive within the
  throttle window into one `router.reload({ only, preserveScroll, preserveState })`.
  The reload runs on the leading and trailing edge. While the tab is hidden,
  events are buffered and the tab reloads once when it becomes visible.
- **Echo.** It adds the `X-SM-Realtime-Stream` header to every Inertia visit
  through `router.on('before')`.
- **Reconnects.** When `EventSource` drops, it reconnects natively. After a `bye`,
  it reopens with jittered backoff and reloads on `hello reconnected`.
- **Host change.** None: no `app.tsx` edit, because the hook starts the manager
  lazily.

### Admin diagnostics page `/realtime` (permission `realtime.view_diagnostics`)

- The page shows this replica's stream counts (total, mine, per channel), the
  transport (in-process or Redis, with Redis health on demand) and the caps.
- A **"Send test event"** button POSTs to `/api/realtime/test` (CSRF and the
  permission). The server broadcasts on `realtime.diagnostics` with
  `to_others=False`. The page itself subscribes with `useRealtime`, so a ping
  counter updates through a partial reload in every open tab. This is the module's
  first real consumer, and what QA and e2e exercise.
- The page has a menu item under admin.

### Settings (DB-backed `RealtimeSettings`, the Settings screen)

`enabled` (True), `heartbeat_seconds` (15), `max_stream_seconds` (900),
`max_streams_per_user` (5), `max_streams_per_tenant` (500), `max_streams_per_ip`
(20) and `client_throttle_ms` (1000). The settings `enabled` and Redis use are
read at startup, so they are marked restart-only.

### Layout

The layout follows `docs/module-layout.md`:

- `module.py` (ModuleMeta, `optional_depends_on` background_tasks)
- `contracts/` (broadcast, ChannelSpec, register_channel, fake)
- `core/` (constants, settings, the tenancy helper)
- `hub/` (hub, the redis transport, the worker publisher, caps)
- `web/` (stream endpoint, test endpoint, middleware, shared props, views)
- `pages/Diagnostics.tsx`
- `ui/` (the manager, hooks, utils/i18n.ts)
- `locales/en.json` and `de.json`
- `tests/` mirrored

There are no DB tables, so no migration. The host gets the dependency and
workspace source, and the expected menu count in `test_menu_labels.py` goes up
by 1. The other changes are the root `testpaths`, `PAGES_ALLOWLIST`, the pyright
`include` for `contracts/`, the CHANGELOG, the README and
`modules/realtime/docs/usage.md` (a guide to adopting it).

## Decisions made (override any of them at approval)

1. **Scope.** The module ships with a diagnostics page as its only consumer.
   Moving existing polling over to it (records, billing, images, pagebuilder)
   becomes follow-up issues, so this PR stays reviewable.
2. **Signed-in users only.** There are no anonymous streams.
3. **Caps are per replica.** They are in-process counters. Cross-replica caps
   through `semaphore` leases would cost a Redis or DB round trip on every
   connect and heartbeat. That becomes a follow-up if it turns out to be needed.
4. **No replay.** Each reconnect does a full reload of the subscribed props, as
   #514 accepts ("lossy, refetch on reconnect").
5. **The framework stays on its current pins (0.0.51).** Version 0.0.52 adds
   nothing this module needs. The bump is a separate PR because it ports
   migrations.
6. **Denied topics are left out silently** and listed in `hello`. The stream is
   not refused with a 403.
7. **There is no `ci-check-no-test-sleeps` script in this repo.** The new tests
   still avoid `sleep`: they use `asyncio.Event`s, a fake clock for timing
   (heartbeat and lifetime are injectable) and `wait_for`. The Redis integration
   test is skipped without `SM_REDIS_URL` and puts `PYTEST_XDIST_WORKER` into its
   channel name.

## Testing

- **pytest (module).** Covers:
  - the hub fan-out and tenant isolation (a tenant-A publish never reaches a
    tenant-B stream);
  - `to_others` exclusion, queue overflow sending `resync`, and channel auth
    (permission, `authorize`, unknown, denied, the 32-topic limit);
  - 401 for anonymous users and API tokens;
  - the caps returning 429, heartbeats on the fake clock, the lifetime `bye`, and
    the revocation `bye` through the `InvalidationBus`;
  - shutdown closing open generators at once;
  - `TenantUnbound` in multi-tenant mode;
  - the worker publisher (fake Redis client, timeout swallowed);
  - the Redis round trip (gated on `SM_REDIS_URL`, namespaced per xdist worker);
  - `FakeBroadcaster` resetting cleanly between tests.
- **vitest.** Covers the manager (a fake `EventSource`): topic registration and
  debounced reconnect, throttled merged reloads, the hidden-tab buffer, the
  header injection and reload-on-reconnect.
- **Host.** Boot test and menu count.
- **e2e.** `tests/e2e/realtime.spec.ts` opens the diagnostics page in two pages
  and clicks "Send test event" in one. The counter updates in both with no manual
  reload.
- **QA in the browser.** The same flow runs against the running app, plus a
  check that the stream closes on sign-out in another tab. Screenshots go in the
  PR.

## Risks

- **Each held SSE connection takes a worker coroutine**, and the 15-minute
  lifetime keeps them bounded. With Starlette's `BaseHTTPMiddleware` (the
  framework's middleware is pure ASGI), streaming responses can buffer. If some
  middleware buffers the stream, the fix needs a framework change: it goes
  upstream as an issue and the design comes back to you.
- **In single-tenant mode `current_tenant_id` may be unbound in requests.** The
  tenant lookup then falls back to the framework's `request_tenant_id` or the
  default tenant, which is checked first in implementation.
- **CSP `connect-src 'self'`** should already cover a same-origin
  `EventSource`. This is checked in the browser.
