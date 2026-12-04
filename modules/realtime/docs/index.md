# Realtime documentation

`simple_module_realtime` tells the browsers watching a resource that it changed.
A module publishes a small invalidation notice (a channel, an optional resource
key and the Inertia props to reload). Every signed-in tab subscribed to that
topic gets it over Server-Sent Events and does one throttled partial reload,
so the new data still comes through the normal page request, with its
authorization. No data travels in the stream.

The design is `docs/superpowers/specs/2026-12-04-realtime-design.md` in the
source repository (#514).

## Who should read what

| You are | Read |
| --- | --- |
| Adding live updates to a module: channels, publishing, the hook, tests | [usage.md](usage.md) |
| Running it: Redis, proxies, caps, shutdown | [usage.md#operations](usage.md#operations) |
| Checking it works in a running host | the **Realtime** admin page at `/realtime` |
