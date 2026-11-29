"""Ensure production and test code never import deprecated framework aliases (#500)."""

from __future__ import annotations

import ast
import re
import sys
from importlib.metadata import entry_points
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
_CORE_FRAMEWORK_PACKAGES = (
    "simple_module_core",
    "simple_module_db",
    "simple_module_hosting",
    "simple_module_test",
)


def _deprecated_framework_paths() -> set[str]:
    """Deprecated paths declared by framework core packages and entry-point modules."""
    declaration = re.compile(r'deprecated_module\(\s*"([\w.]+)"')
    packages = {
        entry.value.split(".")[0] for entry in entry_points(group="simple_module")
    } | set(_CORE_FRAMEWORK_PACKAGES)
    paths = set()
    for package in packages:
        spec = find_spec(package)
        if spec is None or spec.origin is None:
            continue
        for path in Path(spec.origin).parent.rglob("*.py"):
            paths.update(declaration.findall(path.read_text()))
    return paths


def test_deprecated_path_scan_detects_a_declared_alias(tmp_path, monkeypatch):
    ep_pkg = tmp_path / "example"
    ep_pkg.mkdir()
    ep_init = ep_pkg / "__init__.py"
    ep_init.write_text('deprecated_module("example.legacy", use="example.current")\n')

    core_pkg = tmp_path / "core_pkg"
    core_pkg.mkdir()
    core_init = core_pkg / "__init__.py"
    core_init.write_text('deprecated_module("core_pkg.old", use="core_pkg.new")\n')

    monkeypatch.setattr(sys.modules[__name__], "_CORE_FRAMEWORK_PACKAGES", ("core_pkg",))
    monkeypatch.setattr(
        sys.modules[__name__],
        "entry_points",
        lambda **_: [SimpleNamespace(value="example.module:Module")],
    )
    specs = {
        "example": SimpleNamespace(origin=ep_init),
        "core_pkg": SimpleNamespace(origin=core_init),
    }
    monkeypatch.setattr(sys.modules[__name__], "find_spec", specs.get)
    assert _deprecated_framework_paths() == {"example.legacy", "core_pkg.old"}


def test_nothing_imports_a_deprecated_framework_path():
    """The boot test misses imports made later, inside a function: the worker's
    settings load, billing's live check and records' CLI (#273). A published
    module's range is ``<0.1``, so an alias the framework removes would break
    it for every host on the newer build.
    """
    deprecated = _deprecated_framework_paths()
    assert deprecated, "Expected framework deprecated aliases to be discovered"
    offenders = []
    for path in [
        *REPO.glob("modules/*/*/**/*.py"),
        *REPO.glob("host/**/*.py"),
        *REPO.glob("scripts/**/*.py"),
        *REPO.glob("tests/**/*.py"),
    ]:
        if "versions" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
            else:
                continue
            if deprecated.intersection(names):
                offenders.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert offenders == []


@pytest.mark.parametrize(
    "relative_path",
    [
        "modules/example/tests/test_example.py",
        "host/tests/test_example.py",
        "scripts/tests/test_example.py",
        "tests/support.py",
    ],
)
@pytest.mark.parametrize("statement", ["import example.legacy", "from example import legacy"])
def test_import_guard_includes_test_suites(tmp_path, monkeypatch, relative_path, statement):
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True)
    path.write_text(statement + "\n")
    monkeypatch.setattr(sys.modules[__name__], "REPO", tmp_path)
    monkeypatch.setattr(
        sys.modules[__name__], "_deprecated_framework_paths", lambda: {"example.legacy"}
    )

    with pytest.raises(AssertionError, match=relative_path):
        test_nothing_imports_a_deprecated_framework_path()
