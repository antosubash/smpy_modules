"""SimpleModule registration for realtime."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.eventing.invalidation import InvalidationBus
from simple_module_core.modules.app_state import get_inertia_shared_providers
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.settings.module_settings import register_module_settings
from simple_module_core.web.admin_surface import AdminSurface
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_hosting.auth.csrf import RequiresCsrf
from simple_module_hosting.frontend.shared_props import register_inertia_shared_provider

from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.contracts.broadcast import set_active_hub
from sm_realtime.core import constants
from sm_realtime.core.settings import RealtimeServices, RealtimeSettings, get_app_services
from sm_realtime.core.tenancy import configure_publish_tenancy
from sm_realtime.hub.channel_name import web_channel
from sm_realtime.hub.exit_signal import install_exit_hook
from sm_realtime.hub.hub import RealtimeHub
from sm_realtime.hub.redis_transport import RedisTransport, redis_health_check
from sm_realtime.hub.revocation import subscribe_revocations
from sm_realtime.web.endpoints.api import router as api
from sm_realtime.web.endpoints.views import router as stream_router
from sm_realtime.web.origin import OriginStreamMiddleware
from sm_realtime.web.shared_props import realtime_shared_props

_VERSION = importlib.metadata.version("simple_module_realtime")
logger = logging.getLogger(__name__)


class RealtimeModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        # The session-only stream stays on the view router; diagnostics is an admin page.
        view_prefix=constants.VIEW_PREFIX,
        admin=AdminSurface(prefix=constants.ADMIN_PREFIX, menu_group=constants.MENU_GROUP),
        optional_depends_on=[constants._MODULE_AUTH, constants._MODULE_BACKGROUND_TASKS],
        version=_VERSION,
        i18n_audience="admin",
        requires_framework=">=1.0,<2.0",
    )

    def register_settings(self, app: FastAPI) -> None:
        def services_factory(settings: RealtimeSettings) -> RealtimeServices:
            services = get_app_services(app)
            services.settings = settings
            return services

        register_module_settings(
            app,
            constants.PACKAGE,
            RealtimeSettings,
            services_factory,
        )

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            constants.PERM_GROUP,
            [constants.PERM_VIEW_DIAGNOSTICS],
            label_key=constants.PERM_GROUP_KEY,
        )
        registry.map_role(constants.ROLE_ADMIN, [constants.PERM_VIEW_DIAGNOSTICS])

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                label=constants.MENU_LABEL,
                label_key=constants.MENU_LABEL_KEY,
                key=constants.MENU_KEY,
                group=constants.MENU_GROUP,
                url=constants.MENU_URL,
                icon=constants.MENU_ICON,
                order=constants.MENU_ORDER,
                section=MenuSection.ADMIN_SIDEBAR,
                permissions=[constants.PERM_VIEW_DIAGNOSTICS],
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        api_router.include_router(api, dependencies=[Depends(RequiresCsrf())])
        view_router.include_router(stream_router)

    def register_public_routes(self, registry: PublicRouteRegistry) -> None:
        # Let the endpoint answer anonymous EventSource requests (and error probes) with 401.
        registry.add_exact(constants.STREAM_URL, methods={"GET", "HEAD"})

    def register_middleware(self, app: FastAPI) -> None:
        app.add_middleware(OriginStreamMiddleware)

    def register_invalidations(self, bus: InvalidationBus, app: FastAPI) -> None:
        subscribe_revocations(bus, app)

    async def on_startup(self, app: FastAPI) -> None:
        services = get_app_services(app)
        if realtime_shared_props not in (get_inertia_shared_providers(app) or ()):
            register_inertia_shared_provider(app, realtime_shared_props)
        if not services.settings.enabled:
            return

        register_channel(
            app, ChannelSpec(constants.CHANNEL_DIAGNOSTICS, constants.PERM_VIEW_DIAGNOSTICS)
        )
        hub = services.hub = RealtimeHub()
        try:
            configure_publish_tenancy(app)
            set_active_hub(hub)
            services.uninstall_exit_hook = install_exit_hook(hub)
            redis_url = app.state.sm.settings.redis_url
            channel: str | None = None
            if redis_url or services.settings.cross_replica_caps:
                channel = await web_channel(app)
            installation_id = (
                channel.removeprefix(f"{constants.CHANNEL_REDIS}.") if channel else None
            )
            services.caps.configure(
                cross_replica=services.settings.cross_replica_caps,
                namespace=installation_id,
            )
            if services.settings.cross_replica_caps and installation_id is None:
                logger.warning(
                    "Cross-replica stream caps unavailable because installation identity is missing"
                )
            if redis_url:
                if channel is None:
                    logger.warning(
                        "Realtime Redis disabled because installation identity is unavailable"
                    )
                    return
                transport = services.transport = RedisTransport(redis_url, channel, hub)
                await transport.start()
                hub.transport = transport
                registry = app.state.sm.health_registry
                if not any(check.name == constants.CHECK_REDIS for check in registry.all_checks):
                    registry.add(redis_health_check(lambda: services.transport))
        except BaseException:
            # The framework only shuts down modules whose startup completed.
            await self.on_shutdown(app)
            raise

    async def on_shutdown(self, app: FastAPI) -> None:
        services = get_app_services(app)
        # Consumers register channels even when realtime is disabled.
        services.channels.clear()
        hub = services.hub
        if hub is None:
            return
        try:
            await hub.shutdown()
            if services.transport is not None:
                await services.transport.stop()
        finally:
            if services.uninstall_exit_hook is not None:
                services.uninstall_exit_hook()
            services.uninstall_exit_hook = None
            services.hub = None
            services.transport = None
            set_active_hub(None)
            configure_publish_tenancy(None)

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}
