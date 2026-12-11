"""Realtime channel authorization, registration, and invalidation broadcasts."""

from __future__ import annotations

import asyncio
import builtins
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from simple_module_core.access.resources import ResourcePolicy, ResourcePrincipal
from simple_module_db import finalize_session
from sm_realtime.contracts.testing import capture_broadcasts
from sm_realtime.core.settings import RealtimeServices, RealtimeSettings
from sm_records.core import constants, events, live
from sm_records.core.settings import RecordsSettings
from sm_records.core.tenancy import DEFAULT_TENANT, TenancyMode, tenant_scope
from sm_records.models import RecordType
from sm_records.records.services import import_ as import_service
from sm_records.records.services import reindex_runner
from sm_records.records.services.records import create_record
from sm_records.records.services.types import create_type
from sm_records.web.schemas.io import ImportFormat, ImportMode, OnError


def _fake_request(
    db_state,
    *,
    user: object | None = SimpleNamespace(id="u1", roles=["viewer"]),
    tenant_id: str | None = None,
    tenancy_mode: TenancyMode = TenancyMode.SINGLE,
    role_map: dict[str, set[str]] | None = None,
):
    app = FastAPI()
    perms = SimpleNamespace(role_map=role_map) if role_map is not None else None
    app.state.sm = SimpleNamespace(db=db_state, permissions=perms)
    setattr(app.state, constants.PACKAGE, SimpleNamespace(tenancy=tenancy_mode))
    state = SimpleNamespace(user=user, tenant_id=tenant_id)
    return SimpleNamespace(app=app, state=state)


def test_record_type_policy_conforms_to_resource_policy():
    assert isinstance(live.RECORD_TYPE_POLICY, ResourcePolicy)


async def test_authorize_type_rejects_missing_invalid_or_unauthenticated(db_state, db):
    await create_type(db, key="book", label="Book", settings=RecordsSettings(), fields_raw=[])
    await db.commit()
    req = _fake_request(db_state)
    viewer = ResourcePrincipal(user_id="u1", permissions=frozenset({constants.PERM_VIEW}))
    anon = ResourcePrincipal(user_id=None, permissions=frozenset({constants.PERM_VIEW}))
    no_perm = ResourcePrincipal(user_id="u1", permissions=frozenset())

    assert await live.authorize_type(req, viewer, None) is False  # type: ignore[arg-type]
    assert await live.authorize_type(req, viewer, "BAD KEY!") is False  # type: ignore[arg-type]
    assert await live.authorize_type(req, viewer, "missing") is False  # type: ignore[arg-type]
    assert await live.authorize_type(req, anon, "book") is False  # type: ignore[arg-type]
    assert await live.authorize_type(req, no_perm, "book") is False  # type: ignore[arg-type]


async def test_authorize_type_enforces_allowed_roles_and_per_type_grants(db_state, db):
    cfg = RecordsSettings()
    await create_type(
        db,
        key="secret_doc",
        label="Secret",
        settings=cfg,
        fields_raw=[],
        allowed_roles=["editor"],
    )
    await create_type(db, key="open_doc", label="Open", settings=cfg, fields_raw=[])
    await db.commit()
    req = _fake_request(db_state)

    viewer_only = ResourcePrincipal(
        user_id="u1",
        permissions=frozenset({constants.PERM_VIEW}),
        roles=frozenset({"viewer"}),
    )
    editor = ResourcePrincipal(
        user_id="u2",
        permissions=frozenset({constants.PERM_VIEW}),
        roles=frozenset({"editor"}),
    )
    type_granted = ResourcePrincipal(
        user_id="u3",
        permissions=frozenset({constants.PERM_VIEW, "records.type.secret_doc"}),
        roles=frozenset({"viewer"}),
    )
    manager = ResourcePrincipal(
        user_id="u4",
        permissions=frozenset({constants.PERM_MANAGE_TYPES}),
        roles=frozenset({"manager"}),
    )

    assert await live.authorize_type(req, viewer_only, "open_doc") is True  # type: ignore[arg-type]
    assert await live.authorize_type(req, viewer_only, "secret_doc") is False  # type: ignore[arg-type]
    assert await live.authorize_type(req, editor, "secret_doc") is True  # type: ignore[arg-type]
    assert await live.authorize_type(req, type_granted, "secret_doc") is True  # type: ignore[arg-type]
    assert await live.authorize_type(req, manager, "secret_doc") is True  # type: ignore[arg-type]


@pytest.mark.unbound_tenant
async def test_authorize_type_isolates_tenants_and_fails_closed(db_state):
    with tenant_scope("acme"):
        async with db_state.session_factory() as session:
            await create_type(
                session, key="invoice", label="Invoice", settings=RecordsSettings(), fields_raw=[]
            )
            await session.commit()

    viewer = ResourcePrincipal(user_id="u1", permissions=frozenset({constants.PERM_VIEW}))
    acme_req = _fake_request(db_state, tenant_id="acme", tenancy_mode=TenancyMode.MULTI)
    other_req = _fake_request(db_state, tenant_id="beta", tenancy_mode=TenancyMode.MULTI)
    no_tenant_req = _fake_request(db_state, tenant_id=None, tenancy_mode=TenancyMode.MULTI)

    assert await live.authorize_type(acme_req, viewer, "invoice") is True  # type: ignore[arg-type]
    assert await live.authorize_type(other_req, viewer, "invoice") is False  # type: ignore[arg-type]
    assert await live.authorize_type(no_tenant_req, viewer, "invoice") is False  # type: ignore[arg-type]


def test_register_realtime_channel_mounted_idempotent_and_absent(monkeypatch):
    bare_app = FastAPI()
    assert live.register_realtime_channel(bare_app) is False

    mounted_app = FastAPI()
    mounted_app.state.sm_realtime = RealtimeServices(settings=RealtimeSettings())
    assert live.register_realtime_channel(mounted_app) is True
    assert constants.REALTIME_CHANNEL in mounted_app.state.sm_realtime.channels
    # Calling again during an in-process lifespan restart is idempotent.
    assert live.register_realtime_channel(mounted_app) is True

    real_import = builtins.__import__

    def _block_realtime(name, *args, **kwargs):
        if name == "sm_realtime.contracts" or name.startswith("sm_realtime."):
            raise ImportError("realtime not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_realtime)
    assert live.register_realtime_channel(mounted_app) is False
    assert (
        live.broadcast_type_invalidation(
            "book",
            event=constants.REALTIME_EVENT_REINDEXED,
            only=constants.REALTIME_REINDEX_ONLY,
            tenant_id=DEFAULT_TENANT,
        )
        is False
    )


async def test_reindex_runner_broadcasts_after_commit(db_state, db):
    cfg = RecordsSettings()
    rtype = await create_type(
        db,
        key="article",
        label="Article",
        settings=cfg,
        fields_raw=[{"key": "title", "type": "text", "label": "Title", "indexed": True}],
    )
    await create_record(db, rtype, data={"title": "Hello"}, settings=cfg)
    rtype.reindex_pending = {"title": "2026-01-01T00:00:00Z"}
    db.add(rtype)
    await db.commit()
    assert rtype.id is not None

    with capture_broadcasts() as captured:
        rebuilt = await reindex_runner.run_pending(db_state, rtype.id, settings=RecordsSettings())
        await asyncio.sleep(0)

    assert rebuilt == 1
    messages = captured.for_channel(constants.REALTIME_CHANNEL)
    assert len(messages) == 1
    assert messages[0].key == "article"
    assert messages[0].event == constants.REALTIME_EVENT_REINDEXED
    assert messages[0].only == constants.REALTIME_REINDEX_ONLY
    assert messages[0].tenant == DEFAULT_TENANT
    assert messages[0].exclude is None


async def test_import_records_broadcasts_only_after_commit(db):
    cfg = RecordsSettings()
    rtype = await create_type(
        db,
        key="book",
        label="Book",
        settings=cfg,
        fields_raw=[{"key": "title", "type": "text", "label": "Title"}],
    )
    await events.commit(db)
    rtype_id = rtype.id
    payload = json.dumps({"records": [{"data": {"title": "Dune"}}]})

    # Dry run never broadcasts.
    with capture_broadcasts() as captured:
        await import_service.import_records(
            db,
            rtype,
            payload,
            fmt=ImportFormat.JSON,
            options=import_service.ImportOptions(
                mode=ImportMode.CREATE, dry_run=True, on_error=OnError.ABORT
            ),
            settings=cfg,
        )
        await finalize_session(db)
        await asyncio.sleep(0)
    assert captured.for_channel(constants.REALTIME_CHANNEL) == []

    # Rollback discards the queued broadcast.
    with capture_broadcasts() as captured:
        await import_service.import_records(
            db,
            rtype,
            payload,
            fmt=ImportFormat.JSON,
            options=import_service.ImportOptions(
                mode=ImportMode.CREATE, dry_run=False, on_error=OnError.ABORT
            ),
            settings=cfg,
        )
        assert captured.for_channel(constants.REALTIME_CHANNEL) == []
        await events.rollback(db)
        await asyncio.sleep(0)
    assert captured.for_channel(constants.REALTIME_CHANNEL) == []

    # Real commit broadcasts once with only=("records",).
    reloaded = await db.get(RecordType, rtype_id)
    assert reloaded is not None
    with capture_broadcasts() as captured:
        report = await import_service.import_records(
            db,
            reloaded,
            payload,
            fmt=ImportFormat.JSON,
            options=import_service.ImportOptions(
                mode=ImportMode.CREATE, dry_run=False, on_error=OnError.ABORT
            ),
            settings=cfg,
        )
        assert report.created == 1
        assert captured.for_channel(constants.REALTIME_CHANNEL) == []
        await events.commit(db)
        await asyncio.sleep(0)

    messages = captured.for_channel(constants.REALTIME_CHANNEL)
    assert len(messages) == 1
    assert messages[0].key == "book"
    assert messages[0].event == constants.REALTIME_EVENT_IMPORTED
    assert messages[0].only == constants.REALTIME_IMPORT_ONLY
    assert messages[0].tenant == DEFAULT_TENANT
