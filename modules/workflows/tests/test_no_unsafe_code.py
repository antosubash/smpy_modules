"""Workflow state is JSON only: no code in the package can deserialize objects
or run strings as code (spec: Security)."""

from __future__ import annotations

import re
from pathlib import Path

import sm_workflows

_PACKAGE = Path(sm_workflows.__file__).resolve().parent
_FORBIDDEN = re.compile(r"\bpickle\b|\bmarshal\b|\beval\(|\bexec\(")


def test_no_pickle_eval_exec_or_marshal():
    files = sorted(_PACKAGE.rglob("*.py"))
    assert files
    hits = [
        f"{path.relative_to(_PACKAGE)}:{n}: {line.strip()}"
        for path in files
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _FORBIDDEN.search(line)
    ]
    assert hits == []
