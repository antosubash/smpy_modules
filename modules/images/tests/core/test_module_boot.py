"""The skeleton's registrations: permissions, settings, public routes, body limits."""

from __future__ import annotations

from types import SimpleNamespace

from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.web.body_limits import BodyLimitRegistry
from simple_module_core.web.public_routes import PublicRouteRegistry
from sm_images.core import constants
from sm_images.core.settings import ImagesSettings
from sm_images.module import ImagesModule
from sm_images.web.endpoints.public import PUBLIC_BYTES_RATE

EXPECTED_PERMISSIONS = {
    "images.view",
    "images.create",
    "images.publish",
    "images.manage",
    "images.originals.view",
}


def test_module_registers_permissions():
    registry = PermissionRegistry()
    ImagesModule().register_permissions(registry)
    assert set(registry.all_permissions) == EXPECTED_PERMISSIONS
    (group,) = registry.groups
    assert group.name == constants.PERM_GROUP
    assert group.label_key == "images.permission_group"
    # Settings are governed by the framework's ``settings.edit``; a permission
    # that grants nothing must not be offered to admins.
    assert "images.settings" not in registry.all_permissions
    assert not hasattr(constants, "PERM_SETTINGS")


def test_only_boot_time_fields_ask_for_a_restart():
    """``anonymize_weights_path`` is read per run from the worker's settings,
    so the Settings screen must not tell operators to restart for it."""
    restart = {
        name
        for name, field in ImagesSettings.model_fields.items()
        if (field.json_schema_extra or {}).get("requires_restart")
    }
    assert restart == {"tippecanoe_path", "public_asset_base_url"}


def test_settings_ignore_env(monkeypatch):
    monkeypatch.setenv("SM_IMAGES_MAX_IMAGE_BYTES", "1")
    monkeypatch.setenv("MAX_IMAGE_BYTES", "1")
    assert ImagesSettings().max_image_bytes == 50 * 2**20
    # Constructor kwargs are the one source: how the hydrator applies stored values.
    assert ImagesSettings(max_image_bytes=7).max_image_bytes == 7


def test_public_routes_get_only():
    registry = PublicRouteRegistry()
    ImagesModule().register_public_routes(registry)
    for prefix in constants.PUBLIC_PREFIXES:
        assert prefix.endswith("/")
        assert registry.matches("GET", f"{prefix}anything")
        assert registry.matches("HEAD", f"{prefix}anything")
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert not registry.matches(method, f"{prefix}anything")
    assert registry.matches("GET", "/images/c/my-collection")
    # The admin API and console are never exempted, whatever the method.
    for path in ("/api/images", "/api/images/collections", "/admin/images/", "/images"):
        assert not registry.matches("GET", path)


def test_public_image_bytes_have_dedicated_rate():
    """#458: public rendition, display and original routes carry their own
    per-IP rate (600/minute) so gallery thumbnails do not spend the host's
    ``rate_limit_public``, while collection pages and JSON APIs keep it."""
    from simple_module_core.web.rate_limit import RateLimitRegistry

    public, rates = PublicRouteRegistry(), RateLimitRegistry()
    ImagesModule().register_public_routes(public)
    ImagesModule().register_rate_limits(rates)

    byte_paths = (
        "/api/images/public/c/demo/images/1234/r/small",
        "/api/images/public/c/demo/images/1234/display",
        "/api/images/public/c/demo/images/1234/original",
    )
    for path in byte_paths:
        for method in ("GET", "HEAD"):
            pub_rule = public.match(method, path)
            assert pub_rule is not None and pub_rule.rate == PUBLIC_BYTES_RATE
            rate_rule = rates.match(method, path)
            assert rate_rule is not None
            assert (rate_rule.rate, rate_rule.key, rate_rule.methods) == (
                PUBLIC_BYTES_RATE,
                "ip",
                constants.PUBLIC_METHODS,
            )
        assert not public.matches("POST", path)
        assert rates.match("POST", path) is None

    # Collection pages, JSON APIs and PMTiles keep the host's rate_limit_public.
    host_rate_paths = (
        "/images/c/demo",
        "/api/images/public/c/demo/images",
        "/api/images/public/c/demo/points",
        "/api/images/public/c/demo/map.pmtiles",
        "/api/images/public/stats",
    )
    for path in host_rate_paths:
        pub_rule = public.match("GET", path)
        assert pub_rule is not None and pub_rule.rate is None
        assert rates.match("GET", path) is None


async def test_public_image_bytes_do_not_spend_rate_limit_public():
    """Through the real RateLimitMiddleware, bursting public byte routes uses
    their dedicated 600/minute bucket and leaves ``rate_limit_public`` intact
    for collection pages and JSON APIs."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from simple_module_core.web.rate_limit import RateLimitRegistry
    from simple_module_hosting.rate_limit._rate_limit import RateLimitMiddleware

    app = FastAPI()
    public, rates = PublicRouteRegistry(), RateLimitRegistry()
    ImagesModule().register_public_routes(public)
    ImagesModule().register_rate_limits(rates)
    app.state.public_routes = public
    app.state.rate_limit_rules = rates
    app.add_middleware(RateLimitMiddleware, public_rate="2/minute")

    @app.get("/api/images/public/c/{slug}/images/{image_id}/r/{size}")
    @app.get("/api/images/public/c/{slug}/images/{image_id}/display")
    @app.get("/api/images/public/c/{slug}/images/{image_id}/original")
    @app.get("/api/images/public/c/{slug}/images")
    async def _ok():
        return {"ok": True}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        for i in range(4):
            r = await http.get(f"/api/images/public/c/demo/images/{i}/r/small")
            assert r.status_code == 200
        assert (await http.get("/api/images/public/c/demo/images/1/display")).status_code == 200
        assert (await http.get("/api/images/public/c/demo/images/1/original")).status_code == 200
        # Host public rate (2/minute) was untouched by the 6 byte reads above.
        assert (await http.get("/api/images/public/c/demo/images")).status_code == 200
        assert (await http.get("/api/images/public/c/demo/images")).status_code == 200
        assert (await http.get("/api/images/public/c/demo/images")).status_code == 429


def test_body_limits_follow_the_upload_setting():
    registry = BodyLimitRegistry()
    ImagesModule().register_body_limits(registry)
    settings = ImagesSettings(upload_body_max_bytes=123)
    app = SimpleNamespace(state=SimpleNamespace(sm_images=SimpleNamespace(settings=settings)))
    want = 123 + constants.MULTIPART_OVERHEAD_BYTES
    for path in ("/api/images/collections/7/images", "/api/images/uploads/9/parts/1"):
        assert registry.limit_for("POST", path, app) == want
    assert registry.limit_for("GET", "/api/images/collections/7/images", app) is None
    assert registry.limit_for("POST", "/api/images/collections", app) is None


async def test_harness_serves_the_routers(client, storage):
    assert client.app.state.sm_images.settings.batch_max == 50
    assert client.app.state.file_storage.backend is storage
    # The collection routes are mounted, and an anonymous caller is refused.
    assert (await client.get("/api/images/collections")).status_code == 401


async def test_on_startup_installs_the_intent_session_factory(images_app):
    """Handlers call ``object_intent(keys)`` with no factory: ``on_startup`` must
    have set the default to the app's own."""
    from sm_images.core.storage import intents
    from sm_images.models import ObjectIntent
    from sqlalchemy import select

    app, db_state = images_app
    await ImagesModule().on_startup(app)
    assert intents._default_factory is db_state.session_factory
    async with intents.object_intent(["images/default/boot"]):
        pass
    async with db_state.session_factory() as s:
        assert (await s.execute(select(ObjectIntent.key))).scalars().all() == [
            "images/default/boot"
        ]


async def test_on_startup_loads_the_registry_and_sets_the_pipeline_runtime(images_app, storage):
    from sm_images.pipeline import registry, runtime

    app, db_state = images_app
    registry.reset_registry()
    module = ImagesModule()
    try:
        await module.on_startup(app)
        assert registry.is_frozen()
        assert {"exif", "renditions"} <= set(registry.all_steps())
        rt = runtime.current_runtime()
        assert rt.session_factory is db_state.session_factory
        assert rt.store().backend is storage
        assert rt.settings() is app.state.sm_images.settings
        assert rt.bus() is app.state.sm.event_bus
        await module.on_shutdown(app)
        assert runtime.current_runtime() is None
    finally:
        registry.reset_registry()
