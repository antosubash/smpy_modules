"""Record CRUD endpoints — the document half of the JSON API.

Every write here does two things no framework permission expresses on its
own: it requires ``records.edit`` (the router-level dependency) *and* it
passes ``check_type_roles`` — design §10's per-type ``allowed_roles``
narrowing, which has to be called explicitly because it depends on the
specific ``RecordType`` a path names, not on anything ``RequiresPermission``
can see at route-registration time.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core import constants
from sm_records.core.settings import RecordsSettings
from sm_records.models import RecordStatus, RecordType
from sm_records.public_submissions.registration.list_titles import refresh_titles
from sm_records.records.index.query import CursorError, Filter, Sort
from sm_records.records.services import expand as expand_service
from sm_records.records.services import records as record_service
from sm_records.records.services.errors import ValidationFailed
from sm_records.records.services.schema_changes import _duplicates
from sm_records.web.deps import (
    MAX_PAGE,
    PageCursor,
    actor,
    caller_roles,
    check_type_roles,
    get_settings,
    load_allowed_type,
    load_type,
    parse_cursor,
    parse_expand,
    parse_filters,
    parse_sorts,
    parse_trashed,
    request_db,
    require_edit,
    require_view,
)
from sm_records.web.endpoints.api._errors import RecordsErrorRoute
from sm_records.web.endpoints.api._responses import WRITE, responses
from sm_records.web.endpoints.api.translations import translations_of
from sm_records.web.schemas.schemas import (
    RecordCreate,
    RecordPage,
    RecordRead,
    RecordUpdate,
    record_list_read,
    record_read,
)

router = APIRouter(
    prefix="/types/{key}",
    route_class=RecordsErrorRoute,
    responses=responses(*WRITE),
)


def _status(raw: str | None) -> RecordStatus | None:
    if raw is None:
        return None
    try:
        return RecordStatus(raw)
    except ValueError as exc:
        raise ValidationFailed(
            f"status must be 'draft' or 'published', not {raw!r}",
            [{"field": "status", "message": f"unknown status {raw!r}"}],
        ) from exc


@router.get("/records", response_model=RecordPage, dependencies=[require_view])
async def list_records(
    request: Request,
    rtype: RecordType = Depends(load_allowed_type),
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int | None = Query(default=None, ge=1),
    cursor: PageCursor = Depends(parse_cursor),
    filters: list[Filter] = Depends(parse_filters),
    sorts: list[Sort] = Depends(parse_sorts),
    trashed: bool = Depends(parse_trashed),
    expand: list[str] = Depends(parse_expand),
) -> RecordPage:
    """The type's records, or — with ``?trashed=true`` — only its trash.

    There is no other way to enumerate soft-deleted records: without it a
    trashed record is reachable only by a caller who kept its uuid, which
    makes "trash and restore" a feature you can use once. ``trashed`` costs
    ``records.edit`` (``deps.parse_trashed``); every item comes back with
    ``is_deleted: true``, so the shape needs nothing new.

    ``?expand=a,b.c`` resolves those relation paths for the whole page in one
    query per hop (design §9) — never per row, which is the difference between a
    list screen and fifty round trips.

    ``?after=<cursor>`` pages by keyset instead of ``OFFSET`` and
    ``?total=false`` drops the count; both are ``deps.parse_cursor``, which
    also refuses ``page`` and ``after`` together. A malformed cursor, or one
    replayed under a different sort, is a 400 — it cannot be honoured and
    guessing would silently skip rows.

    ``load_allowed_type`` and not ``load_type``: the type's ``allowed_roles``
    narrow this read exactly as they narrow the writes below it (§10).
    """
    try:
        result = await record_service.list_records(
            db,
            rtype,
            settings=settings,
            filters=filters,
            sorts=sorts,
            page=page,
            page_size=page_size,
            trashed=trashed,
            after=cursor.after,
            with_total=cursor.with_total,
        )
    except CursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    expanded = (
        await expand_service.expand(
            db,
            rtype,
            result.items,
            expand,
            roles=caller_roles(request),
            max_refs=settings.max_expand_refs,
        )
        if expand
        else None
    )
    rows = record_list_read(rtype, result.items, expanded=expanded)
    await refresh_titles(db, rtype, rows)
    return RecordPage(
        # ``record_list_read``, not a comprehension over ``record_read``: a
        # list reads each row leniently but does not validate it, so a page of
        # fifty costs one compiled-model pass rather than fifty (``invalid`` is
        # the record editor's badge — see the contracts module).
        items=rows,
        total=result.total,
        total_capped=result.total_capped,
        next_cursor=result.next_cursor,
        page=page,
        page_size=settings.clamp_page_size(page_size),
    )


@router.post("/records", response_model=RecordRead, status_code=201, dependencies=[require_edit])
async def create_record(
    body: RecordCreate,
    request: Request,
    rtype: RecordType = Depends(load_type),
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
    who: str | None = Depends(actor),
) -> RecordRead:
    check_type_roles(request, rtype)
    record = await record_service.create_record(
        db,
        rtype,
        data=body.data,
        settings=settings,
        status=_status(body.status) or RecordStatus.DRAFT,
        slug=body.slug,
        position=body.position,
        actor=who,
        locale=body.locale,
    )
    return record_read(rtype, record)


@router.get("/records/{uuid}", response_model=RecordRead, dependencies=[require_view])
async def get_record(
    uuid: str,
    request: Request,
    rtype: RecordType = Depends(load_allowed_type),
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
    expand: list[str] = Depends(parse_expand),
    with_translations: bool = Query(default=False, alias=constants.TRANSLATIONS_PARAM),
) -> RecordRead:
    """One record, with ``?expand=`` resolving the relation paths it names
    (design §9, #81 — ``author.publisher`` reads two levels). A key that is
    not a relation field of the type is a 400 naming it —
    ``services.expand`` refuses it with the same ``QueryError`` the filter
    grammar uses for an unknown field.

    ``?translations=true`` adds the record's translation group — itself and
    every sibling, trash included (Phase 5 §4.4). One extra query, and opt-in
    rather than always, because the *list* must never pay it: there it would be
    one query per row for a panel only the editor shows.

    ``invalid`` is topped up with the duplicate check
    (``services.schema_changes._duplicates.conflicts_for``) for the same reason the validator
    runs here and not on the list: a ``unique`` field forced on over existing
    duplicates leaves a record whose payload validates and which no write is
    accepted for, and the editor is where an operator finds that out. One
    existence check per filled ``unique`` field, which is what saving the same
    record already costs.
    """
    record = await record_service.get_record(db, rtype, uuid)
    expanded = (
        await expand_service.expand(
            db,
            rtype,
            [record],
            expand,
            roles=caller_roles(request),
            max_refs=settings.max_expand_refs,
        )
        if expand
        else None
    )
    return record_read(
        rtype,
        record,
        expanded=None if expanded is None else expanded[record.uuid],
        translations=await translations_of(db, rtype, record) if with_translations else None,
        extra_invalid=await _duplicates.conflicts_for(db, rtype, record),
    )


@router.put("/records/{uuid}", response_model=RecordRead, dependencies=[require_edit])
async def update_record(
    uuid: str,
    body: RecordUpdate,
    request: Request,
    rtype: RecordType = Depends(load_type),
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
    who: str | None = Depends(actor),
) -> RecordRead:
    check_type_roles(request, rtype)
    # Declared on ``RecordUpdate`` so it is *refused* rather than dropped: a
    # client sending back the record it just read would otherwise get a 200 for
    # a language change that never happened. A record's language is fixed for
    # its lifetime — ``POST /records/{uuid}/translations`` is the only way to
    # have the same content in another one (Phase 5 §4.3).
    if constants.LOCALE_PARAM in body.model_fields_set:
        problem = (
            "locale is fixed for a record's lifetime — create a translation "
            "instead (POST /records/{uuid}/translations)"
        )
        raise ValidationFailed(problem, [{"field": constants.LOCALE_PARAM, "message": problem}])
    record = await record_service.get_record(db, rtype, uuid)
    updated = await record_service.update_record(
        db,
        rtype,
        record,
        expected_version=body.expected_version,
        data=body.data,
        settings=settings,
        status=_status(body.status),
        slug=body.slug,
        position=body.position,
        actor=who,
    )
    return record_read(rtype, updated)
