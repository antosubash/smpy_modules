# SimpleModule Realtime

`simple_module_realtime` is the SimpleModule add-on for tenant-scoped
invalidation. Its design uses Server-Sent Events to tell signed-in browsers
when data has changed. Browsers then reload the affected Inertia props through
the application's existing routes and authorization checks.

## Install

Add `simple_module_realtime` to the host's Python dependencies. The host
discovers the module through the `simple_module` entry point. In this repository,
the demo host resolves it as a workspace dependency.

## Usage

Open **Realtime diagnostics** (`/admin/realtime/`, under System in the admin
sidebar) to inspect stream counts and send a test event. The `admin` role
receives the `realtime.view_diagnostics` permission. The host's Settings screen
controls heartbeat and stream lifetimes, connection limits (per-replica by
default, or cross-replica via `cross_replica_caps` using shared semaphore
leases when replicas share Redis or a database) and client reload throttling.

The session-only stream is `GET /realtime/stream`. Diagnostics exposes
`GET /api/realtime/stats` and `POST /api/realtime/test` under the same
permission as the diagnostics page. Browser sessions send the host's CSRF token
with the test event request.

See the [usage guide](docs/usage.md) for channel authorization, publishing,
React subscriptions, testing and deployment.
