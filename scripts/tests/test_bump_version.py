"""The repo-local bump script must never rewrite framework dependency pins.

The framework repo's version of this script rewrites every ``simple_module_*``
requirement to ``==<version>``. Run here, that would turn
``simple_module_core>=0.0.35,<0.1`` into ``==<this repo's version>`` — pinning
the framework to a version that does not exist. These tests are the guard.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import tomlkit

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "bump_version.py"

sys.path.insert(0, str(SCRIPT.parent))
import bump_version  # noqa: E402  — its targets() is the list of files to copy


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )


def test_dry_run_lists_root_and_module_manifests():
    result = _run("9.9.9", "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "modules/pagebuilder/pyproject.toml" in result.stdout
    assert "modules/pagebuilder/package.json" in result.stdout


def test_framework_pins_are_never_rewritten():
    """A dry run must not claim it would touch any framework requirement."""
    result = _run("9.9.9", "--dry-run")
    assert result.returncode == 0, result.stderr
    for dist in ("simple_module_core", "simple_module_db", "simple_module_hosting"):
        assert dist not in result.stdout


def test_dry_run_leaves_the_tree_untouched():
    before = (REPO / "modules" / "pagebuilder" / "pyproject.toml").read_text()
    _run("9.9.9", "--dry-run")
    assert (REPO / "modules" / "pagebuilder" / "pyproject.toml").read_text() == before


def test_check_current_passes_on_a_synced_tree():
    result = _run("--check-current")
    assert result.returncode == 0, result.stdout + result.stderr


def test_check_fails_on_a_version_the_tree_does_not_have():
    assert _run("--check", "9.9.9").returncode != 0


def test_rejects_a_malformed_version():
    assert _run("not-a-version").returncode == 2


def test_module_version_matches_root_version():
    root = tomlkit.parse((REPO / "pyproject.toml").read_text())["project"]["version"]
    mod = tomlkit.parse((REPO / "modules" / "pagebuilder" / "pyproject.toml").read_text())[
        "project"
    ]["version"]
    assert str(root) == str(mod)


def _copy_of_the_tree(tmp_path: Path) -> Path:
    """The script and every manifest it rewrites, copied under ``tmp_path``.

    A real bump runs against this copy, never the checkout: the script finds
    its root from its own path, so the copy is all it sees. Bumping the real
    tree and restoring it afterwards corrupted it twice — first when the
    restore listed only pagebuilder's manifest, then under pytest-xdist, where
    another worker could snapshot the temporary 9.9.9 mid-bump and "restore"
    it, or a concurrent manifest check could read it.
    """
    root = tmp_path / "repo"
    extras = [REPO / "package-lock.json", REPO / "CHANGELOG.md"]
    for path in [SCRIPT, *bump_version.targets(), *extras]:
        target = root / path.relative_to(REPO)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def _run_in(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    script = root / SCRIPT.relative_to(REPO)
    return subprocess.run(
        [sys.executable, str(script), *args], capture_output=True, text=True, cwd=root, check=False
    )


def test_framework_pins_survive_a_real_bump(tmp_path):
    """A real bump, asserting the pins are unchanged."""
    root = _copy_of_the_tree(tmp_path)
    manifest = root / "modules" / "pagebuilder" / "pyproject.toml"
    original = [str(d) for d in tomlkit.parse(manifest.read_text())["project"]["dependencies"]]

    assert _run_in(root, "9.9.9").returncode == 0

    bumped = tomlkit.parse(manifest.read_text())
    assert str(bumped["project"]["version"]) == "9.9.9"
    deps = [str(d) for d in bumped["project"]["dependencies"]]
    assert deps == original
    assert any(d.startswith("simple_module_core>=") for d in deps)
    assert not any("simple_module_core==" in d for d in deps)


def test_a_real_bump_moves_every_module_not_just_the_first(tmp_path):
    """Every manifest the script discovers lands on the new version together."""
    root = _copy_of_the_tree(tmp_path)
    assert _run_in(root, "9.9.9").returncode == 0
    assert _run_in(root, "--check", "9.9.9").returncode == 0
    assert _run_in(root, "--check-current").returncode == 0


def test_bump_updates_package_lock_workspace_versions_only(tmp_path):
    """A bump syncs workspace versions in package-lock.json without touching external deps."""
    root = _copy_of_the_tree(tmp_path)
    lock_path = root / "package-lock.json"
    before = json.loads(lock_path.read_text(encoding="utf-8"))
    ui_version_before = before["packages"]["node_modules/@simple-module-py/ui"]["version"]

    result = _run_in(root, "9.9.9")
    assert result.returncode == 0, result.stderr

    after = json.loads(lock_path.read_text(encoding="utf-8"))
    assert after["packages"]["modules/pagebuilder"]["version"] == "9.9.9"
    assert after["packages"]["modules/ai"]["version"] == "9.9.9"
    assert after["packages"]["node_modules/@simple-module-py/ui"]["version"] == ui_version_before


def test_check_current_detects_package_lock_drift(tmp_path):
    """A workspace package lagging in package-lock.json fails --check-current."""
    root = _copy_of_the_tree(tmp_path)
    lock_path = root / "package-lock.json"
    data = json.loads(lock_path.read_text(encoding="utf-8"))
    data["packages"]["modules/ai"]["version"] = "0.0.19"
    lock_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    result = _run_in(root, "--check-current")
    assert result.returncode == 1
    assert "package-lock.json (modules/ai)" in result.stderr


def test_bump_promotes_top_unreleased_changelog_heading(tmp_path):
    """Bumping renames the top '(unreleased)' heading and stays idempotent afterwards."""
    root = _copy_of_the_tree(tmp_path)
    changelog = root / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n## 0.0.21 (unreleased)\n\n- item\n\n## 0.0.20\n",
        encoding="utf-8",
    )

    result = _run_in(root, "0.0.21")
    assert result.returncode == 0, result.stderr
    assert "## 0.0.21\n" in changelog.read_text(encoding="utf-8")
    assert "(unreleased)" not in changelog.read_text(encoding="utf-8")
    assert _run_in(root, "--check-current").returncode == 0

    # A second bump when there is no top (unreleased) heading leaves CHANGELOG untouched.
    before = changelog.read_text(encoding="utf-8")
    assert _run_in(root, "0.0.22").returncode == 0
    assert changelog.read_text(encoding="utf-8") == before


def test_check_current_rejects_stale_and_misplaced_changelog_headings(tmp_path):
    """Stale, misplaced, multiple, or duplicate CHANGELOG headings fail --check-current."""
    root = _copy_of_the_tree(tmp_path)
    changelog = root / "CHANGELOG.md"

    # Unreleased version <= current package version (e.g. 0.0.19 or 0.0.20 when at 0.0.20).
    changelog.write_text("# Changelog\n\n## 0.0.19 (unreleased)\n\n## 0.0.18\n", encoding="utf-8")
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "must be newer than current version" in res.stderr

    # Stale (unreleased) heading below a released heading.
    changelog.write_text(
        "# Changelog\n\n## 0.0.20\n\n## 0.0.16 (unreleased)\n",
        encoding="utf-8",
    )
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "must be the top section" in res.stderr

    # Multiple (unreleased) headings.
    changelog.write_text(
        "# Changelog\n\n## 0.0.21 (unreleased)\n\n## 0.0.22 (unreleased)\n",
        encoding="utf-8",
    )
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "multiple (unreleased) headings" in res.stderr

    # Duplicate version heading.
    changelog.write_text("# Changelog\n\n## 0.0.20\n\n## 0.0.20\n", encoding="utf-8")
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "duplicate heading for 0.0.20" in res.stderr
