"""Optional AI-assisted drafting for newsletter campaigns (#394).

``simple_module_ai`` is an optional extra (``ai``). Everything here degrades
cleanly when it is absent or unconfigured; imports stay inside ``client.py``
and touch only ``sm_ai.contracts``.
"""

from __future__ import annotations

from sm_newsletter.ai.client import ai_available, ai_request_dependency
from sm_newsletter.ai.service import (
    DraftFromArticlesResult,
    SuggestSubjectResult,
    draft_from_articles,
    suggest_subject,
)

__all__ = [
    "DraftFromArticlesResult",
    "SuggestSubjectResult",
    "ai_available",
    "ai_request_dependency",
    "draft_from_articles",
    "suggest_subject",
]
