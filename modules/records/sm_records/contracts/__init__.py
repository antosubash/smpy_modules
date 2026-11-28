"""Cross-module contracts for the Records module."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from . import dated, events, newsletter, newsletter_admin, newsletter_import

__all__ = ["dated", "events", "newsletter", "newsletter_admin", "newsletter_import"]
