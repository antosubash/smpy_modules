"""Content snapshots: take, download, upload, and the restore approval gate.

Taking and staging need ``pagebuilder.publish``; only ``pagebuilder.approve``
can apply one. Reading the list or the staged restore takes either.
Self-approval is allowed, matching the page workflow — imports are not held to
a stricter rule than pages without a deliberate decision to tighten both.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from simple_module_db.models.listeners import current_user_id
from starlette.background import BackgroundTask

from pagebuilder.content.snapshots.service import SnapshotService
from pagebuilder.contracts.schemas import (
    ImportApplyResponse,
    ImportDecisionRequest,
    PendingImportRead,
    SnapshotCreateRequest,
    SnapshotListResponse,
    SnapshotRead,
)
from pagebuilder.web.deps import get_snapshot_service
from pagebuilder.web.endpoints.api._deps import (
    require_approve,
    require_publish,
    require_publish_or_approve,
    snapshot_capabilities,
)

router = APIRouter()

_ZIP_MEDIA_TYPE = "application/zip"
_UPLOAD_CHUNK_BYTES = 1024 * 1024


async def _read_bounded(file: UploadFile, max_bytes: int) -> bytes:
    """Read *file*, aborting as soon as it exceeds *max_bytes*.

    ``SnapshotService.upload`` also checks the length, but only after the
    whole body is already in memory — reading unconditionally first defeats
    the cap it exists to enforce. Failing fast here keeps memory bounded by
    the cap (plus one chunk) regardless of how large the client's upload
    actually is.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Bundle exceeds {max_bytes} bytes",
            )


def _actor() -> str | None:
    """Who decided, from the same source every other audit field uses.

    ``PendingImport`` is an ``AuditMixin`` row, so the framework listener is
    already writing ``created_by``/``updated_by`` on it from this ContextVar.
    Reading ``request.state.user`` here instead would be a second, independent
    answer to "who is the current user" on the same row — one that silently
    drifts from the other the moment the auth middleware changes.
    """
    return current_user_id.get()


@router.get(
    "/snapshots",
    response_model=SnapshotListResponse,
    dependencies=[require_publish_or_approve],
)
async def list_snapshots(
    service: SnapshotService = Depends(get_snapshot_service),
) -> SnapshotListResponse:
    """The restore points, for whoever may stage or approve a restore.

    Notes, creators and manifests are not for every signed-in user, so this
    carries the same gate as the pending restore it sits beside.
    """
    return SnapshotListResponse(
        items=[SnapshotRead.model_validate(s) for s in await service.list()],
        sections=service.sections.labels(),
        capabilities=snapshot_capabilities(service.access),
    )


@router.post(
    "/snapshots",
    response_model=SnapshotRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_publish],
)
async def take_snapshot(
    body: SnapshotCreateRequest | None = None,
    service: SnapshotService = Depends(get_snapshot_service),
) -> SnapshotRead:
    snapshot = await service.take(body.note if body else None)
    return SnapshotRead.model_validate(snapshot)


@router.get("/snapshots/{snapshot_id}/download", dependencies=[require_publish])
async def download_snapshot(
    snapshot_id: int,
    service: SnapshotService = Depends(get_snapshot_service),
) -> FileResponse:
    # A temp file rather than an in-memory buffer: a bundle legitimately holds
    # a whole media library, which is not something to hold twice in RAM.
    # ``delete=False`` because FileResponse streams it after this returns; the
    # background task below is what removes it.
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as handle:
        target = Path(handle.name)
    try:
        await service.download(snapshot_id, target)
    except Exception:
        # `service.download` can fail before `write_zip` ever runs (an
        # unknown or concurrently-deleted snapshot id) or partway through
        # it — either way the FileResponse below, and the background task
        # that would otherwise clean this up, is never reached.
        target.unlink(missing_ok=True)
        raise
    return FileResponse(
        target,
        media_type=_ZIP_MEDIA_TYPE,
        filename=f"content-snapshot-{snapshot_id}.zip",
        background=BackgroundTask(target.unlink, missing_ok=True),
    )


@router.post(
    "/snapshots/upload",
    response_model=SnapshotRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_publish],
)
async def upload_snapshot(
    file: UploadFile,
    service: SnapshotService = Depends(get_snapshot_service),
) -> SnapshotRead:
    data = await _read_bounded(file, service.settings.snapshot_max_upload_bytes)
    snapshot = await service.upload(data, note=file.filename)
    return SnapshotRead.model_validate(snapshot)


@router.delete(
    "/snapshots/{snapshot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_publish],
)
async def delete_snapshot(
    snapshot_id: int,
    service: SnapshotService = Depends(get_snapshot_service),
) -> None:
    await service.delete(snapshot_id)


@router.post(
    "/snapshots/{snapshot_id}/restore",
    response_model=PendingImportRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_publish],
)
async def request_restore(
    snapshot_id: int,
    service: SnapshotService = Depends(get_snapshot_service),
) -> PendingImportRead:
    """Stage a restore for approval. Nothing is written to the site here."""
    staged = await service.request_restore(snapshot_id)
    return await service.readable(staged)


@router.get(
    "/imports/pending",
    response_model=PendingImportRead | None,
    dependencies=[require_publish_or_approve],
)
async def get_pending_import(
    service: SnapshotService = Depends(get_snapshot_service),
) -> PendingImportRead | None:
    """The staged restore, its contributed sections redacted for this reader (#80)."""
    staged = await service.pending()
    return await service.readable(staged) if staged else None


@router.post(
    "/imports/{import_id}/approve",
    response_model=ImportApplyResponse,
    dependencies=[require_approve],
)
async def approve_import(
    import_id: int,
    service: SnapshotService = Depends(get_snapshot_service),
) -> ImportApplyResponse:
    result = await service.approve(import_id, _actor())
    return ImportApplyResponse.model_validate(result)


@router.post(
    "/imports/{import_id}/reject",
    response_model=PendingImportRead,
    dependencies=[require_approve],
)
async def reject_import(
    import_id: int,
    body: ImportDecisionRequest | None = None,
    service: SnapshotService = Depends(get_snapshot_service),
) -> PendingImportRead:
    staged = await service.reject(import_id, _actor(), body.note if body else None)
    return await service.readable(staged)
