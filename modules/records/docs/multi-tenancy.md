# Records: multi-tenancy

Every type, record and revision belongs to a tenant, and records decides which
one a request runs in from the host's middleware stack — there is nothing to
turn on inside this module itself.

**Single-tenant host (the default, and every existing install).** No
`SM_MULTI_TENANT`, or `SM_MULTI_TENANT=false`. Nothing changes: every row is
in the tenant `default`, a user's memberships and an `X-Tenant-ID` header are
both ignored, and the module behaves exactly as it did before tenancy
existed. The one thing to check before upgrading past the tenancy migration
is below.

**Multi-tenant host.** Set `SM_MULTI_TENANT=true`, and `SM_TENANT_HEADER` if
anonymous readers or API clients need to name a tenant, then **restart** —
the middleware stack is built once at boot, so an edit of the DB-hydrated
setting alone does not install `TenantMiddleware`. From there:

- **Make every user a member of an organisation.** On framework 0.0.36 a user
  has no tenant column (`users_user.tenant_id` was dropped, upstream
  [#381](https://github.com/antosubash/simple_module_python/issues/381)): they
  belong to tenants through `tenants_membership`, managed by the
  `simple_module_tenants` module at `/tenants/` (create an organisation, invite
  by email, switch). A membership change applies on the user's next request, no
  re-login. The tenant records binds is the organisation's generated `id`, so
  legacy rows in `default` belong to no organisation — see
  [Assigning tenants to users](operations.md#assigning-tenants-to-users)
  before switching a populated install.
- The admin screens and API work in the tenant the framework resolved for
  the request — the user's active organisation — exactly as pagebuilder,
  news and billing do (#112), so a member edits records in the same
  organisation as their pages and articles. A user with no active tenant (no
  membership) — the bootstrap admin included — gets `403` with
  `"code": "tenant_required"` on every records admin screen, even with a
  header sent: records never guesses, and the framework never lets a
  signed-in user pick a tenant they are not a member of by header. The fix is
  to make them a member of an organisation.
- Anonymous readers and headless clients name their tenant with that header
  (or, where the tenants module's `subdomain_base` is set, by subdomain);
  with none, the public API answers its ordinary `404`, the same one an
  unknown type gets. The pagebuilder `RecordsList` block's **Tenant** field
  always sends the literal header `X-Tenant-ID`, whatever `SM_TENANT_HEADER`
  is set to — so using the widget on a host that renamed the header needs
  `SM_TENANT_HEADER=X-Tenant-ID` to match it, and a cross-origin embed
  sending it triggers a CORS preflight.
- **Website forms and newsletters** work in the tenant the public page
  resolved (the organisation's subdomain); the `RecordForm` block sends no
  tenant of its own, and with none resolved the form is the shared `404`. A
  newsletter's confirm and unsubscribe links name their tenant inside the
  signed token, so they work on the apex `public_base_url`, and the hourly
  retention sweep runs once per tenant.
- `/health/ready` needs no login, so records' detail there gives **counts
  only** — no tenant, type, field or language names. The named detail is
  logged at INFO by `sm_records.health`
  ([operations](operations.md#health-checks)).

**`tenant_id` is now a reserved field key**, the same way `invalid` is: an
install whose type already declares one answers `422` to every request that
touches it once the upgrade lands. Check for it *before* upgrading — see
[docs/operations.md](operations.md#upgrading-past-4ecb931245dd-records-rows-gain-a-tenant).

Type keys and record uuids are unique per tenant, not install-wide. A keyset
cursor is bound to the tenant it was minted in; a public answer names the
tenant header in `Vary` (or sends `Cache-Control: private` for a signed-in
reader, whose tenant no request header can express), and a public error is
`no-store` with the same `Vary`; a JSON export names its
tenant, informationally — an import always writes into the importer's tenant,
which is how a tenant is cloned. The records screens receive the tenant they
read as a read-only `tenant` prop, alongside `tenancy_mode`.

The full runbook — upgrading a populated database, switching modes on a live
install, the CLI's `--tenant` and `records tenants`, health details, and the
upstream issues this module works around — is
[docs/operations.md](operations.md#multi-tenancy-operations). Design:
[docs/plans/2026-09-23-records-multitenancy.md](../../../docs/plans/2026-09-23-records-multitenancy.md).
