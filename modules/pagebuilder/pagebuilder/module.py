"""PageBuilder module — drag-and-drop visual page builder."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import logging
from pathlib import Path

from fastapi import APIRouter, FastAPI
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.web.csp import CspSourceRegistry
from simple_module_core.web.menu import MenuRegistry
from simple_module_core.web.public_routes import PublicRouteRegistry

from pagebuilder.core import boot, dead_env, locales, tenancy
from pagebuilder.core.settings import PagebuilderSettings
from pagebuilder.scheduling.scheduler import Scheduler
from pagebuilder.web import menu

_log = logging.getLogger("simple_module.pagebuilder")

_PACKAGE = "pagebuilder"
#: The prefix every key in ``pagebuilder/locales/*.json`` is registered under,
#: so a console string is ``pagebuilder.<section>.<key>``. Deliberately the
#: package name: the frontend derives the same prefix in
#: ``pagebuilder/ui/utils/i18n.ts``, and the two have to agree or every label in
#: the editor renders as its own key.
_LOCALE_NAMESPACE = _PACKAGE
#: The framework's settings module, by ``ModuleMeta.name``. Depending on it is
#: what guarantees the settings registry (``app.state.module_settings_registry`` since
#: framework 0.0.38, ``app.state.settings.module_registry`` before) exists by the time
#: ``register_settings`` runs — the host topo-sorts modules on this field.
_MODULE_SETTINGS = "Settings"
_MODULE_REALTIME = "realtime"


# Read from installed package metadata so pyproject.toml is the single source
# of truth. The lockstep release bump edits pyproject only; a hardcoded string
# here would silently fall behind it.
_VERSION = importlib.metadata.version("simple_module_pagebuilder")


class PagebuilderModule(ModuleBase):
    meta = ModuleMeta(
        name="PageBuilder",
        route_prefix="/api/pagebuilder",
        view_prefix="/pagebuilder",
        depends_on=[_MODULE_SETTINGS],
        optional_depends_on=[_MODULE_REALTIME],
        version=_VERSION,
        # The framework API version (1.0.0) is decoupled from the framework
        # package version (0.0.x) — this range is correct as written.
        requires_framework=">=1.0,<2.0",
    )

    def __init__(self) -> None:
        super().__init__()
        # Pre-seeding this is how a test pins settings without a database:
        # ``register_settings`` hands it to the services container instead of
        # the pydantic defaults, and with no hydration step to overwrite it,
        # it is what every hook then reads.
        self.settings: PagebuilderSettings | None = None
        self._scheduler = Scheduler()

    def _live_settings(self, app: FastAPI) -> PagebuilderSettings:
        """The settings the app is actually running on.

        Read off ``app.state.pagebuilder`` rather than ``self``: the host's
        hydrate step assigns the DB-resolved instance *there*, so the copy the
        module handed over during ``register_settings`` is the pre-hydration
        one. Anything called after lifespan start has to ask the container.
        """
        services = getattr(app.state, _PACKAGE, None)
        settings = getattr(services, "settings", None)
        if settings is None:  # pragma: no cover - register_settings always runs
            settings = self.settings or PagebuilderSettings()
        # Published process-wide here because the model's column default and
        # the public-URL builders are pure functions with no request to read
        # ``app.state`` from.
        locales.use(settings)
        return settings

    def register_public_routes(self, registry: PublicRouteRegistry) -> None:
        """Nothing here — the exemptions are added at startup instead.

        Which paths are public depends on ``content_locales``,
        ``public_route_prefix`` and the two SEO switches, and this hook runs
        during app construction, before the host hydrates those from the
        database. Exempting the defaults here would open ``/p/`` on a site
        whose pages live at ``/pages/`` and leave ``/de/p/`` behind a login.

        ``AuthMiddleware`` reads the registry live, so :func:`boot.
        exempt_public_routes` can fill it from ``on_startup`` — after
        hydration, before the first request.
        """

    def register_menu_items(self, registry: MenuRegistry) -> None:
        """Contribute the admin surface to the host's sidebar (``pagebuilder.web.menu``)."""
        menu.register(registry)

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        from pagebuilder.web.access import (
            build_admin_dependencies,
            build_view_dependencies,
        )
        from pagebuilder.web.endpoints.api import router as api
        from pagebuilder.web.endpoints.views import router as views

        # No settings read here on purpose. Routers are built during app
        # construction, before the host hydrates settings from the DB, so a
        # flag baked in now would be the pydantic default forever — the
        # Settings screen would offer a switch the running app never sees.
        # Both dependencies consult ``app.state.pagebuilder.settings`` per
        # request instead.
        api_router.include_router(api, dependencies=build_admin_dependencies())
        view_router.include_router(views, dependencies=build_view_dependencies())

    async def on_startup(self, app: FastAPI) -> None:
        """Wire the public surface, now that the settings are the real ones.

        Everything here reads configuration the host has just hydrated from
        the database — the languages the site publishes in, where pages serve,
        where media is mounted. See :mod:`pagebuilder.core.boot` for why this is
        late rather than during app construction.
        """
        # First: refuses a host pinned to another default tenant, and fixes
        # the mode every request binds by, before anything touches the DB.
        tenancy.configure(app)
        # Then the fail-closed guard (#335), before the media scan below reads a
        # pagebuilder table: an unbound statement raises instead of reading
        # every tenant's rows.
        db = getattr(getattr(app.state, "sm", None), "db", None)
        if (session_class := getattr(db, "sync_session_class", None)) is not None:
            tenancy.install_guard(session_class)
        settings = self._live_settings(app)
        # Absolute URLs from the client's Host header in production (#355).
        from pagebuilder.web.public_origin import warn_if_unset

        warn_if_unset(app, settings)
        # A leftover SM_PAGEBUILDER_* variable does nothing; say so once (#459).
        dead_env.warn_on_dead_env()
        boot.exempt_public_routes(app, settings)
        boot.mount_public_routers(app, settings)
        await boot.mount_media(app, settings)

        if settings.scheduler_enabled:
            self._scheduler.start(app, settings)

        from pagebuilder.content.chat_provider import register_chat_provider_if_installed

        register_chat_provider_if_installed(app)
        self.register_search_sources(app)
        from pagebuilder.core.live import register_realtime_channel

        register_realtime_channel(app)

    def register_search_sources(self, app: FastAPI) -> None:
        from pagebuilder.content.search_source import register_search_source_if_installed

        register_search_source_if_installed(app)

    async def on_shutdown(self, app: FastAPI) -> None:
        """Stop the scheduler's polling task.

        Not reached through a FastAPI ``shutdown`` event handler — the host
        builds the app with a custom ``lifespan=``, which bypasses the
        router's own event-handler list entirely. This hook is what the
        host's lifespan actually calls on the way down, for every module, in
        reverse start order.
        """
        await self._scheduler.stop()

    def register_settings(self, app: FastAPI) -> None:
        """Register the settings class and mount the services container.

        ``register_module_settings`` records the class so the host can hydrate
        it from the DB at lifespan start — it assigns the result onto the
        container this creates, which is why every later read goes through
        ``app.state.pagebuilder`` rather than a captured local.

        The pre-seeded ``self.settings`` wins when present: that is the hook a
        test uses to pin configuration in a process with no settings rows.
        """
        from simple_module_core.settings.module_settings import register_module_settings

        from pagebuilder.core.errors import install_exception_handlers
        from pagebuilder.core.services import PagebuilderServices

        install_exception_handlers(app)

        register_module_settings(
            app,
            _PACKAGE,
            PagebuilderSettings,
            lambda defaults: PagebuilderServices(settings=self.settings or defaults),
        )
        # Publish immediately as well as from ``on_startup``: the model's
        # ``locale`` column default is a pure function, and a row written
        # before the app ever starts (a CLI, a migration, a test) still has to
        # come out in the right language. This is the pre-hydration value; it
        # is superseded by ``_live_settings`` at the top of ``on_startup``,
        # before the scheduler starts or any request is served (#129).
        locales.use(self.settings or PagebuilderSettings())

    def register_permissions(self, registry: PermissionRegistry) -> None:
        from pagebuilder.core.permissions import (
            ALL_PERMISSIONS,
            DEFAULT_ROLE_MAP,
        )

        registry.add_group("PageBuilder", list(ALL_PERMISSIONS))
        for role, perms in DEFAULT_ROLE_MAP.items():
            registry.map_role(role, perms)

    def locale_dirs(self) -> dict[str, Path]:
        """Where the editor's own strings live, for the host's i18n registry.

        ``importlib.resources.files`` rather than ``__file__``: the JSON ships
        inside the wheel, so a host that pip-installed pagebuilder has to
        resolve it through the package rather than off a source tree that isn't
        there.

        The directory sits beside :mod:`pagebuilder.core.locales`, which is a
        different thing entirely — that one is the languages a *page* can be
        authored in, this one is the language the *editor* speaks. They coexist
        because the directory has no ``__init__.py``: an import of
        ``pagebuilder.core.locales`` resolves the module, and this joins the path
        without importing anything. Adding an ``__init__.py`` here would shadow
        the module and take the public viewer down with it.
        """
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {_LOCALE_NAMESPACE: base}

    def register_csp_sources(self, registry: CspSourceRegistry) -> None:
        """The editor's bundled font, from the Vite origin in dev; see dev_csp."""
        from pagebuilder.web.dev_csp import vite_font_source

        registry.add_provider(vite_font_source)

    def static_mounts(self) -> dict[str, Path]:
        pkg_root = Path(str(importlib.resources.files("pagebuilder")))
        dist = pkg_root / "static" / "dist"
        if not dist.is_dir():
            return {}
        return {"/modules/pagebuilder/static": dist}
