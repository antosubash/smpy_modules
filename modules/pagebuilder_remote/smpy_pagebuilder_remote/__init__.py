"""Curated ``simple_module_remote`` command provider for PageBuilder."""

from __future__ import annotations

import click
from simple_module_remote.curated.provider import CuratedContext, CuratedProvider

from smpy_pagebuilder_remote._media import register_media
from smpy_pagebuilder_remote._pages import register_pages

__all__ = ["PAGEBUILDER_REQUIRED_OPS", "pagebuilder_provider"]

PAGEBUILDER_REQUIRED_OPS: tuple[str, ...] = (
    "page_builder_list_pages",
    "page_builder_get_page",
    "page_builder_update_page",
    "page_builder_publish_page",
    "page_builder_create_upload",
)


def _register_pagebuilder(group: click.Group, cctx: CuratedContext) -> None:
    register_pages(group, cctx)
    register_media(group, cctx)


def pagebuilder_provider() -> CuratedProvider:
    """Return the ``CuratedProvider`` descriptor for PageBuilder."""
    return CuratedProvider(
        name="pagebuilder",
        tag="PageBuilder",
        required_operations=PAGEBUILDER_REQUIRED_OPS,
        register=_register_pagebuilder,
    )
