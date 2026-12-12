"""Realtime channel authorization, registration, and worker broadcasts for images."""

from __future__ import annotations

import builtins
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sharing.core.policy import canonical_id
from sharing.models import ResourceShare
from simple_module_core.access.resources import ResourcePolicy, ResourcePrincipal
from sm_images.core import constants, live
from sm_images.core.access import COLLECTION_RESOURCE, POLICY
from sm_images.core.tenancy import DEFAULT_TENANT, TenancyMode, tenant_scope
from sm_images.models import Collection, Visibility
from sm_images.module import ImagesModule

from tests.pg_support import make_db_state

sm_realtime = pytest.importorskip("sm_realtime")
from sm_realtime.core.settings import RealtimeServices, RealtimeSettings  # noqa: E402
from sm_realtime.module import RealtimeModule  # noqa: E402


def _fake_request(
    db_state,
    *,
    user: object | None = SimpleNamespace(id="u1"),
    tenant_id: str | None = None,
    tenancy_mode: TenancyMode = TenancyMode.SINGLE,
):
    app = FastAPI()
    app.state.sm = SimpleNamespace(db=db_state)
    setattr(app.state, constants.PACKAGE, SimpleNamespace(tenancy=tenancy_mode))
    state = SimpleNamespace(user=user, tenant_id=tenant_id)
    return SimpleNamespace(app=app, state=state)


def test_policy_conforms_to_resource_policy_and_module_dep() -> None:
    assert isinstance(POLICY, ResourcePolicy)
    assert RealtimeModule().meta.name in ImagesModule().meta.optional_depends_on


@pytest.mark.unbound_tenant
async def test_authorize_collection_enforces_policy_shares_and_tenancy() -> None:
    db_state = await make_db_state()
    try:
        with tenant_scope("acme"):
            async with db_state.session_factory() as db:
                priv = Collection(
                    name="Private",
                    slug="private",
                    owner_id="owner-1",
                    visibility=Visibility.PRIVATE,
                )
                internal = Collection(
                    name="Internal",
                    slug="internal",
                    owner_id="owner-1",
                    visibility=Visibility.INTERNAL,
                )
                db.add_all([priv, internal])
                await db.flush()
                db.add_all(
                    [
                        ResourceShare(
                            resource_type=COLLECTION_RESOURCE,
                            resource_id=canonical_id(priv.id),
                            subject_type="user",
                            subject_id="viewer-1",
                            role="view",
                            granted_by="owner-1",
                        ),
                        ResourceShare(
                            resource_type=COLLECTION_RESOURCE,
                            resource_id=canonical_id(priv.id),
                            subject_type="user",
                            subject_id="editor-1",
                            role="edit",
                            granted_by="owner-1",
                        ),
                    ]
                )
                await db.commit()
                priv_id = str(priv.id)
                internal_id = str(internal.id)

        view_perm = frozenset({constants.PERM_VIEW})
        owner = ResourcePrincipal(user_id="owner-1", permissions=view_perm)
        owner_no_perm = ResourcePrincipal(user_id="owner-1", permissions=frozenset())
        shared_view = ResourcePrincipal(user_id="viewer-1", permissions=view_perm)
        shared_edit = ResourcePrincipal(user_id="editor-1", permissions=view_perm)
        manager = ResourcePrincipal(
            user_id="mgr-1", permissions=frozenset({constants.PERM_VIEW, constants.PERM_MANAGE})
        )
        stranger = ResourcePrincipal(user_id="other-1", permissions=view_perm)
        anon = ResourcePrincipal(user_id=None, permissions=view_perm)

        acme_req = _fake_request(db_state, tenant_id="acme", tenancy_mode=TenancyMode.MULTI)
        beta_req = _fake_request(db_state, tenant_id="beta", tenancy_mode=TenancyMode.MULTI)
        no_tenant = _fake_request(db_state, tenant_id=None, tenancy_mode=TenancyMode.MULTI)

        # Gallery channel (images.collection): requires images.view + ACTION_VIEW.
        assert await live.authorize_collection(acme_req, owner, priv_id) is True  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, owner_no_perm, priv_id) is False  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, shared_view, priv_id) is True  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, manager, priv_id) is True  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, stranger, priv_id) is False  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, stranger, internal_id) is True  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, anon, internal_id) is False  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, owner, None) is False  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, owner, "not-a-uuid") is False  # type: ignore[arg-type]
        assert await live.authorize_collection(acme_req, owner, str(uuid.uuid4())) is False  # type: ignore[arg-type]
        assert await live.authorize_collection(beta_req, owner, priv_id) is False  # type: ignore[arg-type]
        assert await live.authorize_collection(no_tenant, owner, priv_id) is False  # type: ignore[arg-type]

        # Editor-only jobs channel (images.collection_jobs): requires images.view + ACTION_EDIT.
        assert await live.authorize_collection_jobs(acme_req, owner, priv_id) is True  # type: ignore[arg-type]
        assert await live.authorize_collection_jobs(acme_req, shared_edit, priv_id) is True  # type: ignore[arg-type]
        assert await live.authorize_collection_jobs(acme_req, manager, priv_id) is True  # type: ignore[arg-type]
        assert await live.authorize_collection_jobs(acme_req, shared_view, priv_id) is False  # type: ignore[arg-type]
        assert await live.authorize_collection_jobs(acme_req, stranger, internal_id) is False  # type: ignore[arg-type]
        assert await live.authorize_collection_jobs(acme_req, owner_no_perm, priv_id) is False  # type: ignore[arg-type]
        assert await live.authorize_collection_jobs(beta_req, owner, priv_id) is False  # type: ignore[arg-type]
    finally:
        await db_state.engine.dispose()


async def test_register_realtime_channel_mounted_idempotent_and_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare_app = FastAPI()
    assert live.register_realtime_channel(bare_app) is False

    mounted_app = FastAPI()
    mounted_app.state.sm_realtime = RealtimeServices(settings=RealtimeSettings())
    assert live.register_realtime_channel(mounted_app) is True
    channels = mounted_app.state.sm_realtime.channels
    assert constants.REALTIME_COLLECTION_CHANNEL in channels
    assert constants.REALTIME_COLLECTION_JOBS_CHANNEL in channels
    assert channels[constants.REALTIME_COLLECTION_CHANNEL].permission == constants.PERM_VIEW
    assert channels[constants.REALTIME_COLLECTION_JOBS_CHANNEL].permission == constants.PERM_VIEW
    assert live.register_realtime_channel(mounted_app) is True

    real_import = builtins.__import__

    def _block_realtime(name, *args, **kwargs):
        if name == "sm_realtime.contracts" or name.startswith("sm_realtime."):
            raise ImportError("realtime not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_realtime)
    assert live.register_realtime_channel(mounted_app) is False
    assert (
        live.broadcast_collection_sync(
            uuid.uuid4(), event=constants.REALTIME_EVENT_PIPELINE, tenant_id=DEFAULT_TENANT
        )
        is False
    )


def test_broadcast_collection_sync_routes_events_by_channel_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(
        sm_realtime.contracts,
        "broadcast_sync",
        lambda *a, **kw: calls.append((a, kw)) or True,
    )
    cid = uuid.uuid4()
    assert (
        live.broadcast_collection_sync(
            cid, event=constants.REALTIME_EVENT_PIPELINE, tenant_id="acme"
        )
        is True
    )
    assert [c[0][0] for c in calls] == [
        constants.REALTIME_COLLECTION_JOBS_CHANNEL,
        constants.REALTIME_COLLECTION_CHANNEL,
    ]
    calls.clear()
    assert (
        live.broadcast_collection_sync(cid, event=constants.REALTIME_EVENT_IMPORT, tenant_id="acme")
        is True
    )
    assert calls == [
        (
            (constants.REALTIME_COLLECTION_JOBS_CHANNEL,),
            {
                "key": str(cid),
                "event": constants.REALTIME_EVENT_IMPORT,
                "only": (),
                "to_others": False,
                "tenant_id": "acme",
            },
        )
    ]


async def test_broadcast_collection_async_forwards_to_realtime_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[tuple, dict]] = []

    async def _fake_broadcast(*a, **kw):
        calls.append((a, kw))

    monkeypatch.setattr(sm_realtime.contracts, "broadcast", _fake_broadcast)
    cid = uuid.uuid4()
    assert (
        await live.broadcast_collection(
            cid, event=constants.REALTIME_EVENT_REGROUP, tenant_id="acme"
        )
        is True
    )
    assert calls == [
        (
            (constants.REALTIME_COLLECTION_JOBS_CHANNEL,),
            {
                "key": str(cid),
                "event": constants.REALTIME_EVENT_REGROUP,
                "only": (),
                "to_others": False,
                "tenant_id": "acme",
            },
        )
    ]
