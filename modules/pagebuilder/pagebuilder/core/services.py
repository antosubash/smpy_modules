"""Module-scoped state container.

Stored as ``app.state.pagebuilder`` by
:meth:`PagebuilderModule.register_settings`. Set once during boot,
treat as read-only after.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pagebuilder.content.snapshots.registry import SectionRegistry
from pagebuilder.core.settings import PagebuilderSettings
from pagebuilder.media.usage_registry import MediaUsageRegistry


@dataclass
class PagebuilderServices:
    """PageBuilder module singletons."""

    settings: PagebuilderSettings
    bundle_sections: SectionRegistry = field(default_factory=SectionRegistry)
    """Sections other modules contribute to the content bundle (#80), added
    through ``pagebuilder.contracts.bundle.register_section`` from their
    ``on_startup``. Created here, during app construction, so it exists before
    any module starts."""
    media_usage_checkers: MediaUsageRegistry = field(default_factory=MediaUsageRegistry)
    """Sibling-module checkers consulted when checking media usage (#452),
    added through ``pagebuilder.contracts.media_usage.register_media_usage_checker``."""
