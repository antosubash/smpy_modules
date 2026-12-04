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

The scaffold registers the `sm_realtime` settings in the host's Settings screen.
Its defaults set heartbeat and stream lifetimes, connection limits and the
client reload throttle. The `admin` role receives the
`realtime.view_diagnostics` permission. Streaming, publishing and the React
hook are planned for later implementation tasks.
