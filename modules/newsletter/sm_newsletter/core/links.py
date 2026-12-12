"""Relative admin links for Newsletter campaigns."""

from __future__ import annotations

from sm_newsletter.core import constants

__all__ = ["campaign_editor_link", "campaign_report_link"]


def campaign_editor_link(campaign_id: int | None) -> str:
    """Relative admin link to a campaign's editor and sending panel."""
    return f"{constants.VIEW_PREFIX}/campaigns/{campaign_id}"


def campaign_report_link(campaign_id: int) -> str:
    """Relative admin link to a campaign's delivery report."""
    return f"{constants.VIEW_PREFIX}/campaigns/{campaign_id}/report"
