"""Tests for Events's optional ``simple_module_chat`` provider."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from pydantic_ai import ApprovalRequired, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from sm_ai.contracts import AiRequestContext
from sm_chat.agent.toolset import CompositeChatToolset
from sm_chat.contracts import ChatContext, get_chat_provider
from sm_events.core import constants
from sm_events.core.chat_provider import PROVIDER_ID, register_chat_provider_if_installed
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Calendar, RegistrationCount, RegistrationSeat
from sm_events.models.enums import Visibility
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import make_db_state
from tests.support.calendars import seed_event


def _run_ctx(
    session: AsyncSession,
    *,
    tenant_id: str = "default",
    user_id: str = "owner-1",
    permissions: frozenset[str] = frozenset({constants.PERM_VIEW}),
    approved: bool = False,
) -> RunContext[ChatContext]:
    ai_ctx = AiRequestContext(
        tenant_id=tenant_id,
        user_id=user_id,
        roles=frozenset(),
        permissions=permissions,
        session=session,
    )
    return RunContext(
        deps=ChatContext(ai_context=ai_ctx),
        model=TestModel(),
        usage=RunUsage(),
        tool_call_approved=approved,
    )


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    register_chat_provider_if_installed(app)

    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None
    assert provider.id == "events"
    assert provider.title == "Events"
    assert len(provider.suggested_prompts) >= 1


async def test_permission_gating_view_vs_edit(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    assert await composite.get_tools(_run_ctx(db, permissions=frozenset())) == {}

    view_tools = await composite.get_tools(
        _run_ctx(db, permissions=frozenset({constants.PERM_VIEW}))
    )
    assert set(view_tools) == {"events__list_events", "events__get_event"}

    edit_tools = await composite.get_tools(
        _run_ctx(db, permissions=frozenset({constants.PERM_VIEW, constants.PERM_EDIT}))
    )
    assert "events__create_draft_event" in edit_tools


async def test_read_tools_aggregate_counts_and_no_attendee_pii(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    cal = Calendar(
        slug="main",
        name="Main Calendar",
        owner_id="owner-1",
        visibility=Visibility.PUBLIC,
        default_timezone="UTC",
    )
    db.add(cal)
    await db.flush()

    now = datetime.now(UTC)
    ev = await seed_event(
        db,
        cal,
        title="Annual Summit",
        slug="annual-summit",
        status="published",
        starts_at=now + timedelta(days=5),
        ends_at=now + timedelta(days=5, hours=2),
        venue_name="Main Hall",
        registration_capacity=100,
    )
    db.add(
        RegistrationCount(
            event_id=ev.id,
            occurrence_key="master",
            taken=42,
            updated_at=now,
        )
    )
    db.add(
        RegistrationSeat(
            event_id=ev.id,
            occurrence_key="master",
            provider="records",
            target="registrations",
            holder="attendee-secret-uuid-999",
            created_at=now,
        )
    )
    await db.flush()

    ctx = _run_ctx(db)
    tools = await composite.get_tools(ctx)

    listed = await composite.call_tool(
        "events__list_events", {"upcoming_only": True}, ctx, tools["events__list_events"]
    )
    assert len(listed) == 1
    assert listed[0]["title"] == "Annual Summit"
    assert listed[0]["capacity"] == 100
    assert listed[0]["registration_count"] == 42
    assert listed[0]["admin_url"] == f"/admin/events/edit/{ev.id}"

    detail = await composite.call_tool(
        "events__get_event", {"event_id": str(ev.id)}, ctx, tools["events__get_event"]
    )
    assert detail["title"] == "Annual Summit"
    assert detail["venue_name"] == "Main Hall"
    assert detail["capacity"] == 100
    assert detail["registration_count"] == 42

    # Strict privacy: never expose individual seat holders or attendee PII.
    serialized = str(listed) + str(detail)
    assert "attendee-secret-uuid-999" not in serialized
    assert "seats" not in detail
    assert "attendees" not in detail


async def test_create_draft_event_requires_hitl_approval_then_creates_draft(
    db: AsyncSession,
) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)
    perms = frozenset({constants.PERM_VIEW, constants.PERM_EDIT})

    cal = Calendar(
        slug="team",
        name="Team Calendar",
        owner_id="owner-1",
        visibility=Visibility.INTERNAL,
        default_timezone="UTC",
    )
    db.add(cal)
    await db.flush()

    unapproved = _run_ctx(db, permissions=perms, approved=False)
    tools = await composite.get_tools(unapproved)
    args = {
        "title": "Design Workshop",
        "starts_at": "2027-06-15T10:00:00Z",
        "ends_at": "2027-06-15T12:00:00Z",
        "location": "Studio B",
        "description": "Hands-on session.",
    }
    with pytest.raises(ApprovalRequired) as exc_info:
        await composite.call_tool(
            "events__create_draft_event",
            args,
            unapproved,
            tools["events__create_draft_event"],
        )
    assert exc_info.value.metadata == {
        "module": "events",
        "action": "create_draft_event",
    }

    approved = _run_ctx(db, permissions=perms, approved=True)
    created = await composite.call_tool(
        "events__create_draft_event",
        args,
        approved,
        tools["events__create_draft_event"],
    )
    assert created["title"] == "Design Workshop"
    assert created["status"] == "draft"
    assert created["slug"] == "design-workshop"
    assert created["admin_url"].startswith("/admin/events/edit/")


@pytest.mark.unbound_tenant
async def test_tenant_isolation_blocks_cross_tenant_reads() -> None:
    state = await make_db_state()
    try:
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)

        async with state.session_factory() as session_a:
            with tenant_scope("tenant-a"):
                cal_a = Calendar(
                    slug="cal-a",
                    name="Tenant A Calendar",
                    owner_id="owner-a",
                    visibility=Visibility.PUBLIC,
                    default_timezone="UTC",
                )
                session_a.add(cal_a)
                await session_a.flush()
                ev_a = await seed_event(
                    session_a,
                    cal_a,
                    title="Secret Tenant A Event",
                    slug="secret-a",
                    status="published",
                )
                await session_a.commit()
                ev_a_id = ev_a.id

        async with state.session_factory() as session_b:
            ctx_b = _run_ctx(session_b, tenant_id="tenant-b", user_id="owner-b")
            tools = await composite.get_tools(ctx_b)
            assert (
                await composite.call_tool(
                    "events__list_events", {}, ctx_b, tools["events__list_events"]
                )
                == []
            )
            assert await composite.call_tool(
                "events__get_event", {"event_id": str(ev_a_id)}, ctx_b, tools["events__get_event"]
            ) == {"error": "Event not found"}

            provider = get_chat_provider(app, PROVIDER_ID)
            assert provider is not None and provider.context_resolver is not None
            path = f"{constants.VIEW_PREFIX}/edit/{ev_a_id}"
            assert await provider.context_resolver(ctx_b.deps, path) is None

            ctx_a = _run_ctx(session_b, tenant_id="tenant-a", user_id="owner-a")
            resolved = await provider.context_resolver(ctx_a.deps, path)
            assert resolved is not None
            assert "Secret Tenant A Event" in resolved and f"event_id={ev_a_id}" in resolved
            assert "secret-a" in resolved
            assert (
                await provider.context_resolver(ctx_a.deps, f"{constants.VIEW_PREFIX}/edit/new")
                is None
            )
            unauth = _run_ctx(
                session_b, tenant_id="tenant-a", user_id="owner-a", permissions=frozenset()
            ).deps
            assert await provider.context_resolver(unauth, path) is None
    finally:
        await state.engine.dispose()
