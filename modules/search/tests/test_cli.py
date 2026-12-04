"""Unit tests for ``sm_search.cli`` dispatcher (import, flush, status, pause, resume)."""

from __future__ import annotations

from simple_module_db.queries.stored_settings import get_overrides
from sm_search.cli import build_parser, dispatch_cli
from sm_search.core import constants
from sm_search.core.settings import SearchSettings

from tests.conftest import make_doc, make_memory_source


async def test_cli_dispatcher_end_to_end(db_session) -> None:
    """Finding 10: CLI dispatcher handles import, status, pause, resume, and flush."""
    src = make_memory_source(
        "articles",
        {
            "default": [
                make_doc(doc_id="1", title="CLI Doc One"),
                make_doc(doc_id="2", is_published=False),
            ]
        },
    )
    settings = SearchSettings()
    parser = build_parser()

    out_imp = await dispatch_cli(
        parser.parse_args(["import", "--source", "articles"]), db_session, [src], settings
    )
    assert "Indexed 2 document(s)" in out_imp

    out_status = await dispatch_cli(parser.parse_args(["status"]), db_session, [src], settings)
    assert "Documents: 2 total (1 public)" in out_status

    out_pause = await dispatch_cli(parser.parse_args(["pause"]), db_session, [src], settings)
    assert "paused" in out_pause.lower()
    assert settings.indexing_paused is True
    assert (await get_overrides(db_session, constants.PACKAGE)).get("indexing_paused") == (
        "true",
        "bool",
    )

    out_resume = await dispatch_cli(parser.parse_args(["resume"]), db_session, [src], settings)
    assert "resumed" in out_resume.lower()
    assert settings.indexing_paused is False
    assert (await get_overrides(db_session, constants.PACKAGE)).get("indexing_paused") == (
        "false",
        "bool",
    )

    out_flush = await dispatch_cli(
        parser.parse_args(["flush", "--source", "articles"]), db_session, [src], settings
    )
    assert "Flushed 2 document(s)." in out_flush


async def test_cli_run_with_host_boots_real_session_factory(tmp_path, monkeypatch) -> None:
    """Pass 2 #2: _run_with_host uses create_app(None) and db.session_factory()."""
    from simple_module_db import init_db
    from simple_module_db.queries.stored_settings import Base as SettingsBase
    from sm_search.cli import _run_with_host
    from sm_search.models import Base as SearchBase

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'cli_host.db'}"
    state = init_db(db_url)
    async with state.engine.begin() as conn:
        await conn.run_sync(SearchBase.metadata.create_all)
        await conn.run_sync(SettingsBase.metadata.create_all)
    await state.engine.dispose()

    monkeypatch.setenv("SM_DATABASE_URL", db_url)
    monkeypatch.setenv("SM_MODULES_ENABLED", '["settings", "search"]')

    args = build_parser().parse_args(["status"])
    out = await _run_with_host(lambda db, sources, cfg: dispatch_cli(args, db, sources, cfg))
    assert "Documents: 0 total (0 public)" in out
