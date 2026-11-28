"""Import and export of a **type definition** — the schema, not the documents.

Split from :mod:`sm_records.web.endpoints.api.io` for the 300-line cap, along the
seam that module's own docstring draws between "records in bulk" and "type
definitions". Nothing here touches a record: ``mode="update"`` hands the
definition to ``services.types.update_type``, which is the schema editor's own
call, so importing a definition onto a populated type is classified, dry-run
and refused exactly as editing it by hand is.

Mounted beside ``io.router``; the paths are unchanged.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core.settings import RecordsSettings
from sm_records.models import RecordType
from sm_records.records.services import types as type_service
from sm_records.records.services.errors import Conflict, ValidationFailed
from sm_records.web.deps import (
    actor,
    check_type_roles,
    get_settings,
    load_schema_type,
    request_db,
    require_manage_types,
    require_view,
)
from sm_records.web.endpoints.api._errors import RecordsErrorRoute
from sm_records.web.endpoints.api._responses import IMPORT, responses
from sm_records.web.endpoints.api.types import _check_roles_for_discard, apply_update, create_from
from sm_records.web.schemas.io import TypeExport, TypeImportRequest, type_export
from sm_records.web.schemas.schemas import TypeRead

router = APIRouter(route_class=RecordsErrorRoute, responses=responses(*IMPORT))

_UPDATE = "update"


@router.get("/types/{key}/export", response_model=TypeExport, dependencies=[require_view])
async def export_type(rtype: RecordType = Depends(load_schema_type)) -> TypeExport:
    """The type definition alone, in the shape ``POST /types/import`` takes.

    ``load_schema_type``, which is what ``GET /types/{key}`` takes: this is
    the same definition — ``allowed_roles`` included — by another route, so
    it cannot be reachable where that one is not. A ``records.manage_types``
    holder reads it whatever the narrowing says; a caller the type excludes
    gets the 403 every other surface of that type gives them.
    """
    return type_export(rtype)


def _update_changes(request: Request, rtype: RecordType, body: TypeImportRequest) -> dict[str, Any]:
    """The columns a ``mode=update`` import writes — what the body actually sent.

    ``exclude_unset``, exactly as ``PUT /types/{key}`` builds its change set
    (``endpoints/api/types.py``), and for the same reason: a key the caller did
    not send is not a key they asked to change. Passing every attribute of
    ``TypeImportRequest`` instead wrote the *class defaults* over the stored
    row, so a definition that simply did not mention ``allowed_roles``,
    ``is_public`` or ``translatable`` cleared all three — a narrowed type
    silently widened and a public one silently unpublished by a routine
    "import this definition".

    ``allowed_roles`` then carries one rule of its own, because an export
    carries *every* field and a file from another install may name a list this
    one never agreed to: sending a list that differs from the stored one costs
    the same ``check_type_roles`` a record write does. Re-importing this
    install's own export sends the list it already has and is unaffected;
    widening a narrowing the caller is outside of stays where the README puts
    it — on the schema editor and its ``PUT``, where it is what the caller
    asked for rather than a side effect of a file.

    ``key`` is dropped rather than refused: it is the path here — it is what
    resolved ``rtype`` three lines up — so it cannot disagree with itself.

    ``collection``: an echo of the stored value stays in the change set,
    where ``update_type`` drops it; a *different* one is a 409 here. ``PUT
    /types/{key}`` moves a type between collections (#82), copying every
    record into other tables — and a file must not be able to ask for that
    as a side effect of "import this definition". A move is its own request.
    """
    changes = body.model_dump(
        exclude_unset=True,
        exclude={"mode", "expected_version", "force", "orphaned", "key"},
    )
    if changes.get("collection", rtype.collection) != rtype.collection:
        raise Conflict(
            "a type import does not move a type between collections; "
            f"send the change with PUT /api/records/types/{rtype.key}"
        )
    sent_roles = changes.get("allowed_roles")
    if sent_roles is not None and sorted(sent_roles) != sorted(rtype.allowed_roles or []):
        check_type_roles(request, rtype)
    if "fields" in changes:
        changes["fields_raw"] = changes.pop("fields")
    return changes


@router.post("/types/import", response_model=TypeRead, dependencies=[require_manage_types])
async def import_type(
    body: TypeImportRequest,
    request: Request,
    db: AsyncSession = Depends(request_db),
    settings: RecordsSettings = Depends(get_settings),
    who: str | None = Depends(actor),
) -> TypeRead:
    """Create a type from a definition, or update one through the §8 pipeline.

    ``mode="update"`` goes through ``services.types.update_type`` — the schema
    editor's own call — so importing a definition onto a populated type is
    classified, dry-run and refused with a report exactly as editing it by
    hand is, and answers a refusal with the same ``force``/``orphaned``.
    Writing ``fields`` here would be a second schema path with none of §8
    behind it, which is the data loss §8 exists for.
    """
    if body.mode != _UPDATE:
        return await create_from(request, db, body, settings, who)

    if body.expected_version is None:
        raise ValidationFailed(
            "mode=update needs the expected_version of the type it is replacing",
            [{"field": "expected_version", "message": "required when mode=update"}],
        )
    rtype = await type_service.get_type(db, body.key)
    _check_roles_for_discard(request, rtype, body.orphaned)
    changes = _update_changes(request, rtype, body)
    # ``PUT /types/{key}``'s own tail: an imported definition that renames a
    # type, re-icons it, narrows its roles or flips ``show_in_menu`` has moved
    # the sidebar, and nothing else here has.
    return await apply_update(request, db, rtype, body, changes, settings, who)
