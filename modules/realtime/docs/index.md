# Realtime documentation

`simple_module_realtime` tells the browsers watching a resource that it changed.
A module publishes a small invalidation notice (a channel, an optional resource
key, event name and optional Inertia prop names). Realtime delivers notices
on a best-effort basis to authorized subscriptions over Server-Sent Events.
The client can coalesce several notices into one throttled partial reload.
The resource contents come through the normal page request with its existing
authorization checks.

The design is `docs/superpowers/specs/2026-12-04-realtime-design.md` in the
source repository (#514).

## Who should read what

| You are | Read |
| --- | --- |
| Adding live updates to a module: channels, publishing, the hook, tests | [usage.md](usage.md) |
| Running it: Redis, proxies, caps, shutdown | [usage.md#operations](usage.md#operations) |
| Checking it works in a running host | the **Realtime diagnostics** admin page at `/admin/realtime/` |
