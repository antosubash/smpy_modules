"""The anonymous read API (design §10), mounted at ``public_route_prefix``.

**No authentication dependency anywhere in this module, and no read of
``request.state.user``.** That is the point of it: these routes answer a
caller with no session, and the prefix is exempted from ``AuthMiddleware`` by
:mod:`sm_records.core.boot`. Anything that needed to know who was asking would
belong on the admin API instead.

Mounted from ``on_startup`` rather than ``register_routes`` because the prefix
is a database-backed setting, hydrated at lifespan start — see
:mod:`sm_records.core.boot` for why that is both necessary and safe.

Two rules the handlers exist to enforce, beyond what the services do:

* **Every refusal is the same 404.** ``services.public`` raises ``NotFound``
  with one body for a missing type, a private type, a draft and a trashed row
  alike, and ``PublicErrorRoute`` renders it — so the endpoint adds no
  message of its own that could tell them apart.
* **Every bad filter or sort is a 400 naming the field.** The admin API
  answers 409 while a field is mid-reindex (§8.5); §10 refuses to reuse that
  here, because the difference between "cannot" and "cannot right now" is
  operational state an anonymous caller has no business seeing. So
  ``QueryError`` is caught and flattened, reason and all.

Both handlers finish through :mod:`sm_records.web.endpoints.api._public_cache`,
which is the only reason their return annotation is ``Any``: a conditional GET
whose validator matches is answered with a bare ``304``, and a handler that
returns a ``Response`` is one FastAPI hands straight back. The declared
``response_model`` is still what the schema documents and what every other
request is serialised through.

``HEAD`` is declared explicitly, from the same ``PUBLIC_ROUTE_METHODS`` the
exemption is pinned to. Starlette's own ``Route`` adds ``HEAD`` to every
``GET``, but FastAPI's ``APIRoute`` takes the method set verbatim — so a bare
``@router.get`` answers a link checker or a conditional GET with a 405 while
the auth exemption cheerfully allows it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core import constants, locales
from sm_records.core.settings import RecordsSettings
from sm_records.core.tenancy import bind_public
from sm_records.records.index.query import CursorError, Filter, QueryError, Sort
from sm_records.records.services import public as public_service
from sm_records.records.services.public_stats import UnsupportedMetricError, public_stat
from sm_records.web.deps import (
    MAX_PAGE,
    PageCursor,
    get_settings,
    parse_cursor,
    parse_public_filters,
    parse_sorts,
    request_db,
)
from sm_records.web.endpoints.api import _public_cache
from sm_records.web.endpoints.api._errors import PublicErrorRoute
from sm_records.web.endpoints.api._responses import PUBLIC_READ, responses
from sm_records.web.media import public_file_url_template
from sm_records.web.schemas.public import (
    PublicRecordPage,
    PublicRecordRead,
    PublicStatRead,
    public_record_read,
    public_records_read,
)

# ``bind_public`` first, for the reason ``endpoints.api``'s router gives. In
# multi mode a request whose tenant the framework could not resolve is the
# shared 404 before any handler runs (tenancy design §A.3).
router = APIRouter(
    route_class=PublicErrorRoute,
    responses=responses(*PUBLIC_READ),
    dependencies=[Depends(bind_public)],
)

_Handler = TypeVar("_Handler", bound=Callable[..., Any])


def _refused(exc: QueryError) -> HTTPException:
    """A filter or sort this surface will not answer, flattened to one 400.

    ``exc.reason`` is deliberately dropped: ``unknown``, ``not_indexed`` and
    ``reindexing`` are the same sentence to a caller who cannot see the schema,
    and the last of them is a running operation (§10).
    """
    return HTTPException(status_code=400, detail=f"cannot filter or sort by {exc.field!r}")


def _locale(settings: RecordsSettings, locale: str | None) -> str:
    """The one language a public read is of — the listing's rule, shared.

    Absent is the default content locale, never "all"; a value is matched
    case-insensitively against ``content_locales``; anything else, including
    a language since dropped, is a 400 naming it. One function, because the
    stats block's count has to be the listing's ``total`` for every spelling.
    """
    chosen = locales.default(settings) if locale is None else locales.resolve(settings, locale)
    if chosen is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"unknown locale {locale!r}; this site publishes in "
                f"{', '.join(locales.supported(settings))}"
            ),
        )
    return chosen


_READ = sorted(constants.PUBLIC_ROUTE_METHODS)
"""``["GET", "HEAD"]`` — the router and the auth exemption read one constant,
so a verb cannot be answered here and refused there (or the reverse)."""


def _read_route(path: str, **kwargs: Any) -> Callable[[_Handler], _Handler]:
    """Register one handler at ``path`` under every verb in ``_READ``.

    **One route per verb, not one route with two verbs.** FastAPI derives an
    ``operationId`` from the route's name and path and appends the method, but
    it does so per *operation* from a single ``APIRoute`` — so a route
    declaring ``GET`` and ``HEAD`` together emits two operations with the same
    id, warns twice when the schema is built, and breaks any generated client
    for this API. A route each, with the id spelled out, keeps the one
    constant above as the single source of the verb list.
    """

    def decorate(func: _Handler) -> _Handler:
        for method in _READ:
            router.api_route(
                path,
                methods=[method],
                operation_id=f"{func.__name__}_{method.lower()}",
                **kwargs,
            )(func)
        return func

    return decorate


@_read_route("/{type_key}", response_model=PublicRecordPage)
async def list_public_records(
    type_key: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int | None = Query(default=None, ge=1),
    cursor: PageCursor = Depends(parse_cursor),
    filters: list[Filter] = Depends(parse_public_filters),
    sorts: list[Sort] = Depends(parse_sorts),
    locale: str | None = Query(default=None, alias=constants.LOCALE_PARAM),
) -> Any:
    """Published records of a public type, with the admin filter/sort grammar.

    ``page_size`` is clamped to ``max_page_size`` rather than refused, and no
    other parameter is declared beyond the pagination ones: ``expand`` and
    ``trashed`` are not options here, so they arrive as unknown query
    parameters and are ignored, which is what a query string a caller copied
    from the admin UI should do.

    ``?locale=`` names the language this listing is of. **Its absence is the
    default content locale, never "all"** (§4.4): an anonymous reader asks for
    one site, and a merged list is how a German record ends up rendered on an
    English page. A locale that is not configured is a 400 naming it — not the
    flat "cannot filter or sort by" of a refused field, because this one *is*
    a parameter of this route and telling a caller which languages exist is
    not an oracle over private content; it is the site's own front door.

    ``?after=`` and ``?total=false`` are the same contract the admin listing
    has (F11, F4) — an anonymous client walking a large public type is
    precisely the caller that should not be paying for an ``OFFSET`` and a
    count it never reads. A cursor this listing cannot resume from is the same
    flat 400 a refused filter is.
    """
    rtype = await public_service.get_public_type(db, type_key)
    chosen = _locale(settings, locale)
    try:
        result = await public_service.list_public_records(
            db,
            rtype,
            settings=settings,
            locale=chosen,
            filters=filters,
            sorts=sorts,
            page=page,
            page_size=page_size,
            after=cursor.after,
            with_total=cursor.with_total,
        )
    except QueryError as exc:
        raise _refused(exc) from exc
    except CursorError as exc:
        raise HTTPException(status_code=400, detail="cannot resume from that cursor") from exc
    siblings = await public_service.published_siblings(db, rtype, result.items, settings=settings)
    payload = PublicRecordPage(
        items=public_records_read(rtype, result.items, siblings=siblings),
        total=result.total,
        total_capped=result.total_capped,
        next_cursor=result.next_cursor,
        page=page,
        page_size=settings.clamp_page_size(page_size),
        media_url_template=public_file_url_template(request),
    )
    return _public_cache.apply(request, response, payload, settings) or payload


# Registered before ``/{type_key}/{uuid}``: Starlette matches in order, and
# the record route would otherwise take ``stats`` for a uuid and answer 404.
@_read_route("/{type_key}/stats", response_model=PublicStatRead)
async def public_record_stats(
    type_key: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
    metric: str | None = Query(default=None),
    filters: list[Filter] = Depends(parse_public_filters),
    locale: str | None = Query(default=None, alias=constants.LOCALE_PARAM),
) -> Any:
    """``count`` (the default) or ``sum:<field>`` over what the listing shows.

    The listing's gates and bound (``services.public_stats``): a public type,
    published rows in one language, fields the public shape carries, and
    ``max_count`` (``capped``). Refusals are the listing's 400 naming the
    field, and a metric other than those two says it is not supported.
    """
    rtype = await public_service.get_public_type(db, type_key)
    chosen = _locale(settings, locale)
    try:
        value, capped = await public_stat(
            db, rtype, metric=metric, filters=filters, locale=chosen, cap=settings.max_count
        )
    except UnsupportedMetricError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except QueryError as exc:
        raise _refused(exc) from exc
    payload = PublicStatRead(value=value, capped=capped)
    return _public_cache.apply(request, response, payload, settings) or payload


@_read_route("/{type_key}/{uuid}", response_model=PublicRecordRead)
async def get_public_record(
    type_key: str,
    uuid: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
) -> Any:
    """One published record. A draft, a trashed row, an unknown uuid and a
    private type are one and the same 404 (``services.public.NOT_FOUND``).

    **Locale-blind**, and ``?locale=`` is not a parameter here — a uuid names
    exactly one record, in exactly one language (§4.4). Answering a 404 for the
    "wrong" language would make the same address work or not depending on a
    query parameter the caller copied from the listing, and every link a
    language switcher renders points at a sibling in *its* language anyway.

    It is not locale-*blind* about the site's own languages: a record whose
    locale has since been dropped from ``content_locales`` is the shared 404
    here too, because the listing already refuses to name that language (§4.4,
    and the README's "Content languages").
    """
    rtype = await public_service.get_public_type(db, type_key)
    record = await public_service.get_public_record(db, rtype, uuid, settings=settings)
    siblings = await public_service.published_siblings(db, rtype, [record], settings=settings)
    payload = public_record_read(rtype, record, siblings=siblings.get(record.translation_group))
    return _public_cache.apply(request, response, payload, settings) or payload


__all__ = ["router"]
