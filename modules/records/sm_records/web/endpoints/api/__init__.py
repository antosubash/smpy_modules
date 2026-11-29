"""JSON API for the Records module, mounted under ``ROUTE_PREFIX_API``.

``router`` is what :meth:`RecordsModule.register_routes` includes. The
per-resource routers are added to it here as they land, so the host boots at
every intermediate commit.

``public`` is **not** among them: the anonymous read API is mounted at its own
configurable prefix from ``on_startup`` (:mod:`sm_records.core.boot`), because the
prefix is a database-backed setting the host has not hydrated yet at the point
this router is built. Nor is ``public_submissions_public``, the anonymous
website-submission routes (#101): they must not carry this router's tenant
binding or CSRF check, so ``RecordsModule.register_routes`` includes them
beside it, at a fixed prefix.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from simple_module_hosting.auth.csrf import RequiresCsrf

from sm_records.core.tenancy import bind_admin
from sm_records.web.endpoints.api import (
    aggregate,
    bulk,
    io,
    io_types,
    lifecycle,
    preview,
    public_submissions_admin,
    records,
    referrers,
    registration_forms,
    registrations_mine,
    revisions,
    translations,
    types,
)

# The tenant binding is the router's **first** dependency, and FastAPI puts a
# parent router's dependencies ahead of every included route's, so it is first
# for every route below (tenancy design §A.4). Not cosmetic: yield
# dependencies exit in reverse, and ``get_db`` — opened by the permission check
# — commits on its way out, which has to happen while the tenant is still
# bound or an unflushed write reaches the database with none.
#
# Then the framework's CSRF check on every write (#111), billing's dependency:
# the session cookie's SameSite=Lax does not separate the console from an
# organisation's public site, which is same-site with it. Reads pass; the
# anonymous read API is mounted on its own router and never sees this. The
# token reaches the browser through the framework's ``csrfToken`` shared prop.
router = APIRouter(dependencies=[Depends(bind_admin), Depends(RequiresCsrf())])
# Before ``types``: ``/types/{key}/schema/preview/{job}`` is a GET the types
# router has no route for, but keeping the pair adjacent is what makes the
# split between them visible at the mount point.
router.include_router(preview.router)
router.include_router(types.router)
router.include_router(registration_forms.router)
router.include_router(registrations_mine.router)
# Before ``records``: Starlette matches in registration order, and
# ``/types/{key}/records/{uuid}`` would otherwise swallow
# ``/types/{key}/records/export`` as a record whose uuid is "export".
router.include_router(io.router)
# Beside ``io``: the type-definition half of import/export, split off for
# the file cap. Its paths (``/types/import``, ``/types/{key}/export``) are
# distinct from every other router's, so its position is not load-bearing.
router.include_router(io_types.router)
# Before ``records`` for the reason ``io`` is: ``/types/{key}/records/{uuid}``
# would otherwise match ``/types/{key}/records/aggregate`` as a record whose
# uuid is "aggregate".
router.include_router(aggregate.router)
# Before ``records`` for the same reason ``io`` is: both add paths under
# ``/types/{key}/records/{uuid}/…``, and registration order is what Starlette
# matches in.
router.include_router(translations.router)
# Before ``records`` for the same reason, and it is the same resource seen
# from the other side: ``/types/{key}/records/{uuid}/restore`` and
# ``…/purge`` sit under the path ``records`` claims for one record.
router.include_router(lifecycle.router)
# Before ``records`` for the reason the three above are: ``/records/bulk`` and
# ``/records/trash/empty`` sit under the path ``records`` claims for one
# record, and Starlette matches in registration order.
router.include_router(bulk.router)
# Before ``records`` for the same reason: the website-submission actions
# (#101) sit under ``/types/{key}/records/{uuid}/submission/…``.
router.include_router(public_submissions_admin.router)
router.include_router(records.router)
router.include_router(referrers.router)
router.include_router(revisions.router)

__all__ = ["router"]
