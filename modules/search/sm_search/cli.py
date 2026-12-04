"""CLI commands for managing the search index (``smpy search <subcommand>``)."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from sm_search.contracts.registry import list_search_sources
from sm_search.contracts.types import IndexStatus, SearchSource
from sm_search.core.settings import (
    SearchSettings,
    current_settings,
    persist_indexing_paused,
)
from sm_search.core.tenancy import DEFAULT_TENANT
from sm_search.indexing.service import flush_index, get_index_status, reindex_source

app = typer.Typer(help="Search index administration.", no_args_is_help=True)


async def run_import(
    db: AsyncSession,
    sources: Sequence[SearchSource],
    *,
    tenant_id: str = DEFAULT_TENANT,
    source_id: str | None = None,
    with_embeddings: bool = False,
) -> dict[str, int]:
    """Reindex all (or one) registered sources for ``tenant_id``."""
    selected = [s for s in sources if source_id is None or s.id == source_id]
    results: dict[str, int] = {}
    for source in selected:
        results[source.id] = await reindex_source(
            db, tenant_id, source, with_embeddings=with_embeddings
        )
    return results


async def run_flush(
    db: AsyncSession,
    *,
    tenant_id: str = DEFAULT_TENANT,
    source_id: str | None = None,
) -> int:
    """Flush indexed documents for ``tenant_id`` (optionally one source)."""
    return await flush_index(db, tenant_id, source_id=source_id)


async def run_status(
    db: AsyncSession,
    sources: Sequence[SearchSource],
    *,
    tenant_id: str = DEFAULT_TENANT,
    settings: SearchSettings | None = None,
) -> IndexStatus:
    """Return :class:`IndexStatus` for ``tenant_id``."""
    return await get_index_status(db, tenant_id, sources, settings=settings)


def set_indexing_paused(settings: SearchSettings, paused: bool) -> SearchSettings:
    """Update ``indexing_paused`` in-place on ``settings`` and return it."""
    settings.indexing_paused = paused
    return settings


def format_status(status: IndexStatus) -> str:
    """Format :class:`IndexStatus` for terminal output."""
    lines = [
        f"Documents: {status.total_documents} total ({status.public_documents} public)",
        f"Embeddings: {status.embedded_documents}",
        f"Outbox: {status.pending_outbox} pending, {status.failed_outbox} failed",
        f"Paused: {status.indexing_paused} | Semantic: {status.semantic_enabled}",
    ]
    for src in status.sources:
        lines.append(f"  - {src.source_id} ({src.label}): {src.count}")
    return "\n".join(lines)


def pause_current() -> bool:
    """Pause background indexing on the active settings container."""
    set_indexing_paused(current_settings(), True)
    return True


def resume_current() -> bool:
    """Resume background indexing on the active settings container."""
    set_indexing_paused(current_settings(), False)
    return False


def build_parser() -> argparse.ArgumentParser:
    """Argument parser for ``smpy search <subcommand>`` / ``python -m sm_search``."""
    parser = argparse.ArgumentParser(prog="smpy search", description="Manage the search index.")
    sub = parser.add_subparsers(dest="command", required=True)

    imp = sub.add_parser("import", help="Reindex registered search sources.")
    imp.add_argument("--source", dest="source_id", default=None)
    imp.add_argument("--tenant", dest="tenant_id", default=DEFAULT_TENANT)
    imp.add_argument("--embeddings", action="store_true", default=False)

    fls = sub.add_parser("flush", help="Delete indexed documents.")
    fls.add_argument("--source", dest="source_id", default=None)
    fls.add_argument("--tenant", dest="tenant_id", default=DEFAULT_TENANT)

    st = sub.add_parser("status", help="Show index counts and outbox status.")
    st.add_argument("--tenant", dest="tenant_id", default=DEFAULT_TENANT)

    sub.add_parser("pause", help="Pause background outbox draining.")
    sub.add_parser("resume", help="Resume background outbox draining.")
    return parser


async def dispatch_cli(
    args: argparse.Namespace,
    db: AsyncSession,
    sources: Sequence[SearchSource],
    settings: SearchSettings,
) -> str:
    """Execute a parsed CLI command against ``db``, ``sources``, and ``settings``."""
    cmd = args.command
    if cmd == "import":
        counts = await run_import(
            db,
            sources,
            tenant_id=args.tenant_id,
            source_id=args.source_id,
            with_embeddings=bool(args.embeddings or settings.semantic_enabled),
        )
        await db.commit()
        if not counts:
            return "No matching search sources registered."
        parts = ", ".join(f"{sid}={cnt}" for sid, cnt in sorted(counts.items()))
        return f"Indexed {sum(counts.values())} document(s): {parts}"
    if cmd == "flush":
        removed = await run_flush(db, tenant_id=args.tenant_id, source_id=args.source_id)
        await db.commit()
        return f"Flushed {removed} document(s)."
    if cmd == "status":
        status = await run_status(db, sources, tenant_id=args.tenant_id, settings=settings)
        return format_status(status)
    if cmd == "pause":
        set_indexing_paused(settings, True)
        await persist_indexing_paused(db, True)
        await db.commit()
        return "Search indexing paused."
    if cmd == "resume":
        set_indexing_paused(settings, False)
        await persist_indexing_paused(db, False)
        await db.commit()
        return "Search indexing resumed."
    raise ValueError(f"Unknown command: {cmd!r}")


async def _run_with_host(
    callback: Callable[[AsyncSession, tuple[SearchSource, ...], SearchSettings], Awaitable[str]],
) -> str:
    from simple_module_hosting.boot.app_builder import create_app
    from simple_module_hosting.config.settings import Settings

    fastapi_app = create_app(Settings())
    async with fastapi_app.router.lifespan_context(fastapi_app):
        db_mgr: Any = fastapi_app.state.sm.db
        sources = list_search_sources(fastapi_app)
        settings = current_settings(fastapi_app)
        async with db_mgr.async_session_factory() as db:
            return await callback(db, sources, settings)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``python -m sm_search``."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    output = asyncio.run(
        _run_with_host(lambda db, sources, settings: dispatch_cli(args, db, sources, settings))
    )
    print(output)
    return 0


@app.callback()
def _cli_root() -> None:
    """Search index administration."""


@app.command("import")
def import_command(
    source: str | None = typer.Option(None, "--source", help="Only reindex this source id."),
    tenant: str = typer.Option(DEFAULT_TENANT, "--tenant", help="Tenant id."),
    embeddings: bool = typer.Option(False, "--embeddings", help="Also generate embeddings."),
) -> None:
    """Reindex registered search sources."""
    ns = argparse.Namespace(
        command="import", source_id=source, tenant_id=tenant, embeddings=embeddings
    )
    typer.echo(asyncio.run(_run_with_host(lambda db, src, cfg: dispatch_cli(ns, db, src, cfg))))


@app.command("flush")
def flush_command(
    source: str | None = typer.Option(None, "--source", help="Only flush this source id."),
    tenant: str = typer.Option(DEFAULT_TENANT, "--tenant", help="Tenant id."),
) -> None:
    """Delete indexed documents."""
    ns = argparse.Namespace(command="flush", source_id=source, tenant_id=tenant)
    typer.echo(asyncio.run(_run_with_host(lambda db, src, cfg: dispatch_cli(ns, db, src, cfg))))


@app.command("status")
def status_command(
    tenant: str = typer.Option(DEFAULT_TENANT, "--tenant", help="Tenant id."),
) -> None:
    """Show index counts and outbox status."""
    ns = argparse.Namespace(command="status", tenant_id=tenant)
    typer.echo(asyncio.run(_run_with_host(lambda db, src, cfg: dispatch_cli(ns, db, src, cfg))))


@app.command("pause")
def pause_command() -> None:
    """Pause background outbox draining."""
    ns = argparse.Namespace(command="pause")
    typer.echo(asyncio.run(_run_with_host(lambda db, src, cfg: dispatch_cli(ns, db, src, cfg))))


@app.command("resume")
def resume_command() -> None:
    """Resume background outbox draining."""
    ns = argparse.Namespace(command="resume")
    typer.echo(asyncio.run(_run_with_host(lambda db, src, cfg: dispatch_cli(ns, db, src, cfg))))
