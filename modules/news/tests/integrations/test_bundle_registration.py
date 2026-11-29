"""News joins pagebuilder's content bundle only where pagebuilder is mounted (#80)."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from news.core import locales as news_locales
from news.core.settings import NewsSettings
from news.integrations import pagebuilder as pb
from news.integrations.bundle import NewsBundleSection
from news.module import NewsModule
from pagebuilder.contracts.bundle import BundleSection
from pagebuilder.core.settings import PagebuilderSettings
from pagebuilder.module import PagebuilderModule
from simple_module_core.settings.module_settings import ModuleSettingsRegistry

from tests.support.bundle_app import bundle_host


def test_nothing_registers_without_pagebuilder(monkeypatch) -> None:
    monkeypatch.setattr(pb, "available", lambda: False)
    assert pb.register_bundle_section(SimpleNamespace(state=SimpleNamespace())) is False


def test_unavailable_pagebuilder_does_not_inspect_app_state(monkeypatch) -> None:
    monkeypatch.setattr(pb, "available", lambda: False)
    assert pb.register_bundle_section(object()) is False


def test_a_pagebuilder_without_the_bundle_contract_registers_nothing(monkeypatch) -> None:
    import builtins

    real_import = builtins.__import__

    def without_contract(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "pagebuilder.contracts" and "bundle" in (fromlist or ()):
            raise ImportError("cannot import name 'bundle'")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", without_contract)
    assert pb.register_bundle_section(SimpleNamespace(state=SimpleNamespace())) is False


def test_nothing_registers_where_pagebuilder_is_installed_but_not_mounted() -> None:
    assert pb.register_bundle_section(SimpleNamespace(state=SimpleNamespace())) is False


def test_the_section_satisfies_the_contract() -> None:
    section = NewsBundleSection()
    assert isinstance(section, BundleSection)
    assert (section.name, section.required, section.readable_versions) == (
        "news",
        False,
        frozenset({1}),
    )
    # Every count capture writes and apply reports has a label (#80): the
    # snapshot list and the approve result both name them through these.
    assert set(section.count_label_keys) == {
        "articles",
        "categories",
        "tags",
        "redirects",
        "created",
        "overwritten",
        "redirects_dropped",
        "category_respelled",
    }
    assert section.capture_permissions == {"news.edit"}
    assert section.apply_permissions == {"news.edit", "news.publish"}


def test_importing_news_does_not_import_the_bundle_section() -> None:
    """``news.integrations.bundle`` imports pagebuilder at module scope, so only
    ``register_bundle_section`` may import it — never booting news itself."""
    probe = textwrap.dedent("""
        import sys
        import news.models, news.module, news.content.service, news.core.settings
        import news.web.endpoints.api, news.web.endpoints.views
        from news.integrations import pagebuilder
        assert "news.integrations.bundle" not in sys.modules, "imported eagerly"
        print("ok")
    """)
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().endswith("ok")


@pytest.mark.asyncio
async def test_on_startup_registers_the_section_on_a_pagebuilder_host(tmp_path) -> None:
    async with bundle_host(tmp_path, news=False) as client:
        app = client.app  # type: ignore[attr-defined]
        registry = app.state.pagebuilder.bundle_sections
        assert registry.get("news") is None
        module = NewsModule()
        module.register_settings(app)
        try:
            await module.on_startup(app)
            assert isinstance(registry.get("news"), NewsBundleSection)
        finally:
            # `on_startup` publishes the content languages process-wide
            # (`news.core.locales.use`); left behind, every later test in this
            # worker would mount the viewer for this app's languages only.
            await module.on_shutdown(app)
            news_locales.reset()


def test_same_app_lifespan_can_start_twice(tmp_path) -> None:
    news = NewsModule()
    news.settings = NewsSettings(scheduler_enabled=False)
    pagebuilder = PagebuilderModule()
    pagebuilder.settings = PagebuilderSettings(
        media_root=tmp_path / "media",
        snapshot_root=tmp_path / "snapshots",
        scheduler_enabled=False,
    )

    @asynccontextmanager
    async def lifespan(app):
        await pagebuilder.on_startup(app)
        await news.on_startup(app)
        try:
            yield
        finally:
            await news.on_shutdown(app)
            await pagebuilder.on_shutdown(app)

    app = FastAPI(lifespan=lifespan)
    app.state.settings = SimpleNamespace(module_registry=ModuleSettingsRegistry())
    pagebuilder.register_settings(app)
    news.register_settings(app)
    for _ in range(2):
        with TestClient(app):
            assert isinstance(app.state.pagebuilder.bundle_sections.get("news"), NewsBundleSection)
            assert len(app.state.pagebuilder.bundle_sections) == 1


def test_a_different_contributor_claiming_news_is_refused() -> None:
    from pagebuilder.content.snapshots.registry import SectionRegistry

    class OtherSection(NewsBundleSection):
        """A different contributor claiming the same name."""

    registry = SectionRegistry()
    registry.register(OtherSection())
    app = SimpleNamespace(
        state=SimpleNamespace(
            pagebuilder=SimpleNamespace(bundle_sections=registry),
        )
    )
    with pytest.raises(ValueError, match="bundle section 'news' is already registered"):
        pb.register_bundle_section(app)


@pytest.mark.parametrize("conflicting", [False, True])
def test_rebuilt_registry_is_registered_or_rejects_a_conflict(conflicting) -> None:
    from pagebuilder.content.snapshots.registry import SectionRegistry

    app = SimpleNamespace(
        state=SimpleNamespace(pagebuilder=SimpleNamespace(bundle_sections=SectionRegistry()))
    )
    assert pb.register_bundle_section(app) is True
    replacement = SectionRegistry()
    if conflicting:

        class OtherSection(NewsBundleSection):
            pass

        replacement.register(OtherSection())
    app.state.pagebuilder.bundle_sections = replacement
    if conflicting:
        with pytest.raises(ValueError, match="bundle section 'news' is already registered"):
            pb.register_bundle_section(app)
    else:
        assert pb.register_bundle_section(app) is True
        assert isinstance(replacement.get("news"), NewsBundleSection)


def test_failed_registration_can_retry_and_another_app_registers_independently() -> None:
    from pagebuilder.content.snapshots.registry import SectionRegistry

    first = SimpleNamespace(state=SimpleNamespace())
    assert pb.register_bundle_section(first) is False
    second = SimpleNamespace(state=SimpleNamespace())
    for app in (first, second):
        app.state.pagebuilder = SimpleNamespace(bundle_sections=SectionRegistry())
        assert pb.register_bundle_section(app) is True
        assert pb.register_bundle_section(app) is True
        assert len(app.state.pagebuilder.bundle_sections) == 1
    assert first.state.pagebuilder.bundle_sections is not second.state.pagebuilder.bundle_sections
