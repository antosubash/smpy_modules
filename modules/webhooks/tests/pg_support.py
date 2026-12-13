"""This suite's window onto the repo-level Postgres opt-in.

The decision — in-memory SQLite, or the Postgres database an environment
variable names — belongs to ``tests/pg_support.py`` at the repo root.
``SM_TEST_DATABASE_URL`` selects the backend; every module in the repo reads it.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any


def _shared() -> Any:
    """Load ``<repo>/tests/pg_support.py`` under a name of its own."""
    name = "smpy_tests_pg_support"
    module = sys.modules.get(name)
    if module is None:
        path = Path(__file__).resolve().parents[3] / "tests" / "pg_support.py"
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


_pg = _shared()

TEST_URL: str = _pg.TEST_URL
USING_POSTGRES: bool = _pg.USING_POSTGRES
SQLITE_URL: str = _pg.SQLITE_URL
arm_reset = _pg.arm_reset


def _extra_metadata() -> list[Any]:
    extra: list[Any] = []
    try:
        from permissions.models import Base as PermissionsBase
    except ImportError:  # pragma: no cover
        pass
    else:
        extra.append(PermissionsBase.metadata)
    try:
        from audit_log.models import Base as AuditLogBase
    except ImportError:  # pragma: no cover
        pass
    else:
        extra.append(AuditLogBase.metadata)
    return extra


async def make_db_state(*, file: Path | None = None) -> Any:
    """A ``DatabaseState`` with an empty webhooks schema, on either backend."""
    from sm_webhooks.models import Base

    return await _pg.make_db_state(Base.metadata, *_extra_metadata(), file=file)
