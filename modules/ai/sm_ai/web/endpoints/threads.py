"""REST & SSE endpoints for server-owned AI conversation threads."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic_ai import CancellationToken
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_ai.agents.attachments import AttachmentValidationError
from sm_ai.agents.registry import get_agent
from sm_ai.agents.runtime import stream_agent
from sm_ai.agents.types import AgentRuntimeError
from sm_ai.core import constants, services, tenancy
from sm_ai.metering.turns import TurnMeteringError, charge_turn
from sm_ai.streaming.payload import PayloadValidationError, parse_turn_payload
from sm_ai.streaming.tanstack import (
    EVENT_RUN_ERROR,
    EVENT_TEXT_MESSAGE_CONTENT,
    EVENT_TEXT_MESSAGE_START,
    EVENT_TOOL_CALL_START,
    encode_stream,
)
from sm_ai.threads.protocol import ThreadRecord
from sm_ai.usage.logger import record_usage
from sm_ai.web.agent_context import authorize_agent_and_scope, build_request_context
from sm_ai.web.thread_adapter import (
    SessionThreadStoreAdapter,
    format_pending_approvals,
    format_ui_messages,
)
from sm_ai.web.thread_schemas import (
    ThreadCancelOut,
    ThreadCreateIn,
    ThreadDetailOut,
    ThreadListOut,
    ThreadSummaryOut,
    to_thread_summary,
)

router = APIRouter(dependencies=[Depends(tenancy.bind_admin)])

_OUTPUT_EVENTS = frozenset(
    {EVENT_TEXT_MESSAGE_START, EVENT_TEXT_MESSAGE_CONTENT, EVENT_TOOL_CALL_START}
)


def _session_factory(request: Request) -> Any:
    sm = getattr(request.app.state, "sm", None)
    db = getattr(sm, "db", None)
    return getattr(db, "session_factory", None)


async def _close_async_iter(iterator: Any) -> None:
    aclose = getattr(iterator, "aclose", None)
    if aclose is not None:
        await aclose()


async def _load_authorized_thread(
    request: Request,
    db: AsyncSession,
    thread_id: str,
    *,
    request_metadata: dict[str, Any] | None = None,
) -> tuple[ThreadRecord, Any, Any]:
    tenant_id = tenancy.bound_tenant()
    app_services = services.get_app_services(request.app)
    base_ctx = await build_request_context(
        request, tenant_id=tenant_id, session=db, request_metadata=request_metadata
    )
    thread = await app_services.thread_store.get_thread(db, thread_id, user_id=base_ctx.user_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    definition = get_agent(request.app, thread.agent_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    context = await build_request_context(
        request,
        tenant_id=tenant_id,
        session=db,
        scope_type=thread.scope_type,
        scope_id=thread.scope_id,
        request_metadata=request_metadata,
    )
    await authorize_agent_and_scope(definition, context)
    return thread, definition, context


@router.get(constants.ROUTE_THREADS, response_model=ThreadListOut)
async def list_threads(
    request: Request,
    db: AsyncSession = Depends(get_db),
    agent_id: str | None = Query(default=None),
    scope_type: str | None = Query(default=None),
    scope_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ThreadListOut:
    context = await build_request_context(request, tenant_id=tenancy.bound_tenant(), session=db)
    store = services.get_app_services(request.app).thread_store
    rows = await store.list_threads(
        db,
        user_id=context.user_id,
        agent_id=agent_id,
        scope_type=scope_type,
        scope_id=scope_id,
        limit=limit,
        offset=offset,
    )
    return ThreadListOut(threads=[to_thread_summary(r) for r in rows])


@router.post(constants.ROUTE_THREADS, response_model=ThreadSummaryOut, status_code=201)
async def create_thread(
    data: ThreadCreateIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ThreadSummaryOut:
    definition = get_agent(request.app, data.agent_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    context = await build_request_context(
        request,
        tenant_id=tenancy.bound_tenant(),
        session=db,
        scope_type=data.scope_type,
        scope_id=data.scope_id,
    )
    await authorize_agent_and_scope(definition, context)
    store = services.get_app_services(request.app).thread_store
    created = await store.create_thread(
        db,
        user_id=context.user_id,
        agent_id=definition.id,
        scope_type=data.scope_type,
        scope_id=data.scope_id,
        title=data.title,
    )
    return to_thread_summary(created)


@router.get(constants.ROUTE_THREAD_BY_ID, response_model=ThreadDetailOut)
async def get_thread(
    thread_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ThreadDetailOut:
    thread, _definition, _context = await _load_authorized_thread(request, db, thread_id)
    store = services.get_app_services(request.app).thread_store
    messages = await store.list_messages(db, thread.id)
    summary = to_thread_summary(thread)
    return ThreadDetailOut(
        **summary.model_dump(),
        messages=format_ui_messages(messages),
        pending_approvals=format_pending_approvals(thread.pending_approval),
    )


@router.delete(constants.ROUTE_THREAD_BY_ID, status_code=204)
async def delete_thread(
    thread_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    context = await build_request_context(request, tenant_id=tenancy.bound_tenant(), session=db)
    store = services.get_app_services(request.app).thread_store
    deleted = await store.delete_thread(db, thread_id, user_id=context.user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Thread not found")
    return Response(status_code=204)


@router.post(constants.ROUTE_THREAD_CANCEL, response_model=ThreadCancelOut)
async def cancel_thread(
    thread_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ThreadCancelOut:
    context = await build_request_context(request, tenant_id=tenancy.bound_tenant(), session=db)
    app_services = services.get_app_services(request.app)
    cancelled = await app_services.thread_store.request_cancel(
        db, thread_id, user_id=context.user_id
    )
    if not cancelled:
        raise HTTPException(status_code=404, detail="Thread not found")
    local_signalled = app_services.cancel_local(thread_id)
    return ThreadCancelOut(cancelled=True, local_signalled=local_signalled)


@router.post(constants.ROUTE_THREAD_MESSAGES)
async def post_thread_message(
    thread_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        raw_body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON request body") from exc
    try:
        parsed = parse_turn_payload(raw_body)
    except PayloadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    thread, definition, context = await _load_authorized_thread(
        request, db, thread_id, request_metadata=parsed.request_metadata
    )
    tenant_id = tenancy.bound_tenant()
    try:
        charge = await charge_turn(
            request, tenant_id=tenant_id, is_resume=parsed.resume is not None
        )
    except TurnMeteringError as exc:
        outcome = str(exc.body.get("detail") or "quota_exceeded")
        await record_usage(
            source=f"agent:{definition.id}",
            tier=definition.tier,
            outcome=outcome,
            tenant_id=tenant_id,
            session_factory=_session_factory(request),
        )
        return exc.to_response()

    app_services = services.get_app_services(request.app)
    adapter = SessionThreadStoreAdapter(
        app_services.thread_store,
        tenant_id=tenant_id,
        user_id=context.user_id,
        session_factory=_session_factory(request),
        fallback_session=db,
    )
    token = CancellationToken()

    chunk_stream = stream_agent(
        definition,
        parsed.content,
        context=context,
        store=adapter,
        thread_id=thread.id,
        attachments=parsed.attachments,
        resume=parsed.resume,
        cancellation_token=token,
    )
    chunk_iter = chunk_stream.__aiter__()
    try:
        first_chunk = await chunk_iter.__anext__()
    except AttachmentValidationError as exc:
        await _close_async_iter(chunk_iter)
        await charge.refund()
        return JSONResponse(
            {"detail": "invalid_attachment", "message": str(exc)}, status_code=422
        )
    except AgentRuntimeError as exc:
        await _close_async_iter(chunk_iter)
        await charge.refund()
        return JSONResponse(
            {"detail": exc.code, "message": exc.message}, status_code=exc.status_code
        )
    except BaseException:
        await _close_async_iter(chunk_iter)
        await charge.refund()
        raise

    app_services.register_cancel_token(thread.id, token)

    async def _chained_chunks() -> AsyncIterator[Mapping[str, Any]]:
        emitted_output = False
        try:
            yield first_chunk
            async for chunk in chunk_iter:
                ctype = chunk.get("type")
                if ctype in _OUTPUT_EVENTS:
                    emitted_output = True
                elif ctype == EVENT_RUN_ERROR and not emitted_output:
                    await charge.refund()
                yield chunk
        finally:
            await _close_async_iter(chunk_iter)
            app_services.clear_cancel_token(thread.id, token)

    return StreamingResponse(
        encode_stream(_chained_chunks()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
