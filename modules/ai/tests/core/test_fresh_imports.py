"""Fresh-interpreter import checks ensuring no circular dependencies exist."""

from __future__ import annotations

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "module_name",
    [
        "sm_ai.agents",
        "sm_ai.agents.runtime",
        "sm_ai.streaming",
        "sm_ai.threads",
        "sm_ai.contracts",
    ],
)
def test_fresh_subprocess_import(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Importing {module_name} failed:\n{proc.stderr}"
