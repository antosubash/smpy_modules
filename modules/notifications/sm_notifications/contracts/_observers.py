"""Hooks the test fake attaches to ``notify()`` (kept apart so a patch cannot be bypassed)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

observers: list[Callable[[str, str, str, str | None, str | None], Any]] = []
