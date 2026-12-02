"""SQLModel tables owned by ``simple_module_ai``."""

from __future__ import annotations

from sm_ai.models._base import Base
from sm_ai.models.thread import THREAD_SEQ_CONSTRAINT, AiMessage, AiThread

__all__ = ["THREAD_SEQ_CONSTRAINT", "AiMessage", "AiThread", "Base"]
