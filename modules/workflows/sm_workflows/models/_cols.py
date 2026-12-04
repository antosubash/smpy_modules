"""Column helpers shared by the model files."""

from __future__ import annotations

from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db.models.types import AwareDateTime
from sqlalchemy import JSON, Column, ForeignKey, String
from sqlmodel import Field

from sm_workflows.core import constants


def dt_col(*, index: bool = False, nullable: bool = True) -> Any:
    """A timezone-aware timestamp. A ``NOT NULL`` one defaults to now (UTC),
    Python-side, so it never depends on the database's clock."""
    kwargs: dict[str, Any] = {"default_factory": utcnow} if not nullable else {"default": None}
    return Field(
        **kwargs, sa_type=AwareDateTime(), sa_column_kwargs={"nullable": nullable, "index": index}
    )


def json_col(*, nullable: bool = True) -> Any:
    """A JSON document: values pass through ``dump_json`` first, so only JSON is stored."""
    return Field(default=None, sa_column=Column(JSON, nullable=nullable))


def run_fk() -> Any:
    """The owning run; its rows go with it."""
    return Field(
        sa_column=Column(
            String(constants.RUN_ID_LEN),
            ForeignKey(f"{constants.TABLE_RUN}.id", ondelete="CASCADE"),
            nullable=False,
        )
    )


def counter() -> Any:
    """A ``NOT NULL`` integer starting at 0."""
    return Field(default=0, sa_column_kwargs={"nullable": False})
