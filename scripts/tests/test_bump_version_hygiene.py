"""Lockfile and CHANGELOG hygiene tests for ``scripts/bump_version.py``."""

from __future__ import annotations

import json

import pytest

from scripts.tests.test_bump_version import _copy_of_the_tree, _run_in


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


@pytest.mark.parametrize(
    ("mutation", "expected_err"),
    [
        ("missing_file", "file not found"),
        ("malformed_json", "invalid JSON"),
        ("missing_packages", "missing 'packages' object"),
        ("missing_workspace", "package-lock.json (modules/ai): missing"),
    ],
)
def test_package_lock_errors_fail_before_writing_manifests(tmp_path, mutation, expected_err):
    """Missing or broken package-lock.json fails check, dry-run, and bump atomically."""
    root = _copy_of_the_tree(tmp_path)
    lock_path = root / "package-lock.json"
    manifest_path = root / "pyproject.toml"
    manifest_before = manifest_path.read_text(encoding="utf-8")

    if mutation == "missing_file":
        lock_path.unlink()
    elif mutation == "malformed_json":
        lock_path.write_text("{not valid json", encoding="utf-8")
    elif mutation == "missing_packages":
        lock_path.write_text('{"name": "smpy_modules"}\n', encoding="utf-8")
    elif mutation == "missing_workspace":
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        del data["packages"]["modules/ai"]
        lock_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    for args in (("--check-current",), ("9.9.9", "--dry-run"), ("9.9.9",)):
        res = _run_in(root, *args)
        assert res.returncode == 1, args
        assert expected_err in res.stderr
        assert manifest_path.read_text(encoding="utf-8") == manifest_before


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

    before = changelog.read_text(encoding="utf-8")
    assert _run_in(root, "0.0.22").returncode == 0
    assert changelog.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    ("top_heading", "target_version"),
    [
        ("## 0.0.22 (unreleased)", "0.0.21"),
        ("## 0.0.21 (unreleased)", "0.0.21-rc1"),
    ],
)
def test_bump_preserves_newer_unreleased_changelog_heading(tmp_path, top_heading, target_version):
    """Re-applying an older release or cutting a prerelease never consumes newer notes."""
    root = _copy_of_the_tree(tmp_path)
    changelog = root / "CHANGELOG.md"
    original = f"# Changelog\n\n{top_heading}\n\n- future item\n\n## 0.0.20\n"
    changelog.write_text(original, encoding="utf-8")

    dry = _run_in(root, target_version, "--dry-run")
    assert dry.returncode == 0, dry.stderr
    assert "CHANGELOG.md" not in dry.stdout

    res = _run_in(root, target_version)
    assert res.returncode == 0, res.stderr
    assert "CHANGELOG.md" not in res.stdout
    assert changelog.read_text(encoding="utf-8") == original


def test_check_current_rejects_stale_and_misplaced_changelog_headings(tmp_path):
    """Stale, misplaced, multiple, or duplicate CHANGELOG headings fail --check-current."""
    root = _copy_of_the_tree(tmp_path)
    changelog = root / "CHANGELOG.md"

    for stale in ("0.0.19", "0.0.20", "0.0.20rc1"):
        changelog.write_text(
            f"# Changelog\n\n## {stale} (unreleased)\n\n## 0.0.18\n", encoding="utf-8"
        )
        res = _run_in(root, "--check-current")
        assert res.returncode == 1, stale
        assert "must be newer than current version" in res.stderr

    # Prerelease newer than current version is allowed as top unreleased heading.
    changelog.write_text(
        "# Changelog\n\n## 0.0.21rc1 (unreleased)\n\n## 0.0.20\n", encoding="utf-8"
    )
    assert _run_in(root, "--check-current").returncode == 0

    changelog.write_text("# Changelog\n\n## 0.0.20\n\n## 0.0.16 (unreleased)\n", encoding="utf-8")
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "must be the top section" in res.stderr

    changelog.write_text(
        "# Changelog\n\n## 0.0.21 (unreleased)\n\n## 0.0.22 (unreleased)\n",
        encoding="utf-8",
    )
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "multiple (unreleased) headings" in res.stderr

    changelog.write_text("# Changelog\n\n## 0.0.20\n\n## 0.0.20\n", encoding="utf-8")
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "duplicate heading for 0.0.20" in res.stderr


def test_equivalent_prerelease_headings_rejected_in_check_and_bump(tmp_path):
    """Normalized PEP 440 equivalents (e.g. 0.0.21rc1 vs 0.0.21-rc1) collide in check and bump."""
    root = _copy_of_the_tree(tmp_path)
    changelog = root / "CHANGELOG.md"
    manifest = root / "pyproject.toml"
    manifest_before = manifest.read_text(encoding="utf-8")

    changelog.write_text("# Changelog\n\n## 0.0.21-rc1\n\n## 0.0.21rc1\n", encoding="utf-8")
    res = _run_in(root, "--check-current")
    assert res.returncode == 1
    assert "duplicate heading" in res.stderr

    changelog.write_text(
        "# Changelog\n\n## 0.0.21-rc1 (unreleased)\n\n## 0.0.21rc1\n",
        encoding="utf-8",
    )
    bump = _run_in(root, "0.0.21-rc1")
    assert bump.returncode == 1
    assert "already exists" in bump.stderr
    assert manifest.read_text(encoding="utf-8") == manifest_before


def test_fenced_code_blocks_ignored_when_scanning_changelog(tmp_path):
    """Heading-like lines inside fenced code blocks are ignored by check and bump."""
    root = _copy_of_the_tree(tmp_path)
    changelog = root / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "```markdown\n"
        "## 0.0.19 (unreleased)\n"
        "```\n\n"
        "## 0.0.21 (unreleased)\n\n"
        "- real change\n\n"
        "## 0.0.20\n",
        encoding="utf-8",
    )

    assert _run_in(root, "--check-current").returncode == 0
    res = _run_in(root, "0.0.21")
    assert res.returncode == 0, res.stderr
    after = changelog.read_text(encoding="utf-8")
    assert "```markdown\n## 0.0.19 (unreleased)\n```" in after
    assert "\n## 0.0.21\n\n- real change\n" in after
