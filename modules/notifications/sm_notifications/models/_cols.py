"""Column helpers shared by the model files."""

from __future__ import annotations

from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db.models.types import AwareDateTime
from sqlmodel import Field


def dt_col(*, nullable: bool = True) -> Any:
    """A timezone-aware timestamp. A ``NOT NULL`` one defaults to now (UTC),
    Python-side, so it never depends on the database's clock."""
    kwargs: dict[str, Any] = {"default_factory": utcnow} if not nullable else {"default": None}
    return Field(**kwargs, sa_type=AwareDateTime(), sa_column_kwargs={"nullable": nullable})
