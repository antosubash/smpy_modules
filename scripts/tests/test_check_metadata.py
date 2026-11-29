"""The root pytest `testpaths` must name exactly the module directories (#118)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_metadata

REPO = Path(__file__).resolve().parents[2]


def _repo(tmp_path: Path, modules: list[str], testpaths: list[str]) -> Path:
    for name in modules:
        (tmp_path / "modules" / name / "tests").mkdir(parents=True)
        (tmp_path / "modules" / name / "pyproject.toml").write_text("", encoding="utf-8")
    for fixed in check_metadata.NON_MODULE_TESTPATHS:
        (tmp_path / fixed).mkdir(parents=True, exist_ok=True)
    listed = ", ".join(f'"{p}"' for p in testpaths)
    (tmp_path / "pyproject.toml").write_text(
        f"[tool.pytest.ini_options]\ntestpaths = [{listed}]\n", encoding="utf-8"
    )
    return tmp_path


def test_matching_testpaths_pass(tmp_path):
    root = _repo(
        tmp_path, ["a", "b"], ["host/tests", "modules/a/tests", "modules/b/tests", "scripts/tests"]
    )
    assert check_metadata.check_testpaths(root) == []


def test_module_missing_from_testpaths_fails(tmp_path):
    root = _repo(tmp_path, ["a", "b"], ["host/tests", "modules/a/tests", "scripts/tests"])
    errors = check_metadata.check_testpaths(root)
    assert len(errors) == 1
    assert "modules/b/tests" in errors[0]
    assert "missing" in errors[0]


def test_testpath_without_a_module_fails(tmp_path):
    root = _repo(
        tmp_path, ["a"], ["host/tests", "modules/a/tests", "modules/gone/tests", "scripts/tests"]
    )
    errors = check_metadata.check_testpaths(root)
    assert len(errors) == 1
    assert "modules/gone/tests" in errors[0]


def test_missing_host_or_scripts_testpath_fails(tmp_path):
    root = _repo(tmp_path, ["a"], ["modules/a/tests"])
    errors = "\n".join(check_metadata.check_testpaths(root))
    assert "missing 'host/tests'" in errors
    assert "missing 'scripts/tests'" in errors


def test_main_reports_testpath_drift(tmp_path, capsys):
    root = _repo(tmp_path, ["a"], ["host/tests", "scripts/tests"])
    assert check_metadata.main(["--root", str(root)]) == 1
    assert "modules/a/tests" in capsys.readouterr().err


def test_repo_testpaths_match_modules():
    assert check_metadata.check_testpaths(REPO) == []


def test_remote_cli_provider_package_naming(tmp_path):
    base = (
        'description = "Curated CLI"\n'
        'readme = "README.md"\n'
        'license = "MIT"\n'
        'keywords = ["simple-module"]\n'
        "[project.urls]\n"
        f'Repository = "{check_metadata.CANONICAL_REPO}"\n'
        '[project.entry-points."simple_module_remote.commands"]\n'
        'pagebuilder = "smpy_pagebuilder_remote:pagebuilder_provider"\n'
    )
    ok = tmp_path / "ok.toml"
    ok.write_text(f'[project]\nname = "smpy_pagebuilder_remote"\n{base}', encoding="utf-8")
    assert check_metadata.check_python_package(ok) == []

    bad = tmp_path / "bad.toml"
    bad.write_text(f'[project]\nname = "pagebuilder_cli"\n{base}', encoding="utf-8")
    errors = check_metadata.check_python_package(bad)
    assert len(errors) == 1
    assert "smpy_*_remote" in errors[0]

    server_bad = tmp_path / "server_bad.toml"
    server_bad.write_text(
        '[project]\nname = "smpy_foo_remote"\n'
        'description = "Not a remote provider"\n'
        'readme = "README.md"\n'
        'license = "MIT"\n'
        'keywords = ["simple-module"]\n'
        "[project.urls]\n"
        f'Repository = "{check_metadata.CANONICAL_REPO}"\n',
        encoding="utf-8",
    )
    server_errors = check_metadata.check_python_package(server_bad)
    assert len(server_errors) == 1
    assert "simple_module_" in server_errors[0]
