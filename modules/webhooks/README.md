# simple_module_webhooks

Tenant-scoped outbound webhooks for SimpleModule hosts with HMAC-SHA256 signing,
SSRF protection, exponential-backoff retries, circuit breaking, secret rotation,
and an admin delivery log.

## Install

```bash
pip install simple_module_webhooks
```

The module registers via the `simple_module` entry point (`webhooks`) and depends
on `Settings` and `BackgroundTasks`. Run your host's migrations to create the
`webhooks_endpoint` and `webhooks_delivery` tables, and include the `webhooks`
queue in your Celery worker and beat processes.

## Usage

### Registering and emitting events

Other modules import only from `sm_webhooks.contracts`:

```python
from sm_webhooks.contracts import emit_event, register_event

register_event(
    "orders.created",
    label_key="orders.webhooks.created",
    description_key="orders.webhooks.created_desc",
)

# Inside a request handler's DB transaction (requires an active tenant binding, or pass tenant_id=...):
await emit_event(db, "orders.created", {"order_id": str(order.id)})
```

From an async Celery worker without an open session, call `await emit_event_in_worker(event_name, payload, tenant_id=...)`.

### Verifying signatures

Every outbound request carries:

- `X-Webhook-Signature: t=<unix_ts>,v1=<hex>` (and a second `v1=<prev_hex>` during secret rotation grace periods)
- `X-Webhook-Event: <event_name>`
- `X-Webhook-Id: <event_id>`

Compute `HMAC-SHA256(signing_secret.encode("utf-8"), f"{t}.".encode("ascii") + raw_body)` and compare in constant
time against any `v1` value in the header while checking `t` against a replay
window (for example, 5 minutes).

## Permissions & Routes

- `webhooks.view`: view endpoints and delivery history (`/admin/webhooks`, `GET /api/webhooks/*`)
- `webhooks.manage`: create, edit, delete, rotate secrets, send test events, and redeliver (`POST/PATCH/DELETE /api/webhooks/*`)

Both permissions are mapped to the `admin` role by default.

## Settings

Configured in the host Settings screen under `sm_webhooks`:

- `enabled` (default `true`): kill switch for outbound delivery
- `allow_http_localhost` (default `false`): permit `http://localhost` / `127.0.0.1` for local development only
- `max_consecutive_failures` (default `10`): auto-disable an endpoint after this many consecutive dead deliveries
- `retention_days` (default `30`): daily prune window for delivery logs
- `secret_rotation_grace_hours` (default `24`): dual-signing grace window after rotating an endpoint secret
- `request_timeout_seconds` (default `10.0`): per-attempt HTTP timeout
