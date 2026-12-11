"""Bump the version of every publishable package in this repo, in lockstep.

Rewrites ``project.version`` in the root ``pyproject.toml`` and in every
``modules/*/pyproject.toml``, ``version`` in every ``modules/*/package.json``,
the matching workspace entries in ``package-lock.json``, and promotes the top
``## <ver> (unreleased)`` heading in ``CHANGELOG.md`` to ``## <version>``.

Deliberately does NOT touch dependency specifiers. The framework repo's
script rewrites every ``simple_module_*`` requirement to ``==<version>``;
here those requirements point at the *framework's* versions, which move
independently of this repo's. Rewriting them would pin the framework to a
version that does not exist. ``scripts/tests/test_bump_version.py`` guards
this.

Usage:
  python scripts/bump_version.py 0.2.0
  python scripts/bump_version.py 0.2.0 --dry-run
  python scripts/bump_version.py --check 0.2.0
  python scripts/bump_version.py --check-current
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import tomlkit
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+([-.]?(a|b|rc|alpha|beta)\d*)?$")
CHANGELOG_HEADING_RE = re.compile(
    r"^## (?P<version>\d+\.\d+\.\d+(?:[-.]?(?:a|b|rc|alpha|beta)\d*)?)"
    r"(?P<unreleased>\s+\(unreleased\))?\s*$"
)
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})")


def _iter_changelog_headings(lines: list[str]) -> list[tuple[int, str, bool]]:
    """Return ``(line_index, version, is_unreleased)`` outside fenced code blocks."""
    headings: list[tuple[int, str, bool]] = []
    fence: tuple[str, int] | None = None
    for idx, line in enumerate(lines):
        if fence is not None:
            ch, length = fence
            if re.match(rf"^ {{0,3}}{re.escape(ch)}{{{length},}}\s*$", line):
                fence = None
            continue
        open_match = _FENCE_OPEN_RE.match(line)
        if open_match:
            token = open_match.group("fence")
            if token[0] == "~" or "`" not in line[open_match.end() :]:
                fence = (token[0], len(token))
                continue
        match = CHANGELOG_HEADING_RE.match(line)
        if match:
            headings.append((idx, match.group("version"), bool(match.group("unreleased"))))
    return headings


def targets() -> list[Path]:
    """Every manifest carrying this repo's lockstep version."""
    modules = REPO_ROOT / "modules"
    return [
        REPO_ROOT / "pyproject.toml",
        *sorted(modules.glob("*/pyproject.toml")),
        *sorted(modules.glob("*/package.json")),
    ]


def _workspace_keys() -> list[str]:
    modules = REPO_ROOT / "modules"
    return [
        p.parent.relative_to(REPO_ROOT).as_posix() for p in sorted(modules.glob("*/package.json"))
    ]


def read_version(path: Path) -> str:
    if path.suffix == ".toml":
        return str(tomlkit.parse(path.read_text(encoding="utf-8"))["project"]["version"])
    return str(json.loads(path.read_text(encoding="utf-8"))["version"])


def write_version(path: Path, version: str) -> None:
    if path.suffix == ".toml":
        # tomlkit preserves comments and formatting, so the diff is one line.
        doc = tomlkit.parse(path.read_text(encoding="utf-8"))
        doc["project"]["version"] = version
        path.write_text(tomlkit.dumps(doc), encoding="utf-8")
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    data["version"] = version
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _plan_package_lock(
    expected: str,
) -> tuple[list[str], tuple[Path, dict[str, object], list[tuple[str, str]]] | None]:
    """Validate ``package-lock.json`` and collect workspace version updates."""
    ws_keys = _workspace_keys()
    if not ws_keys:
        return [], None
    lock_path = REPO_ROOT / "package-lock.json"
    if not lock_path.exists():
        return ["package-lock.json: file not found"], None
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"package-lock.json: invalid JSON ({exc.msg})"], None
    packages = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(packages, dict):
        return ["package-lock.json: missing 'packages' object"], None

    errors: list[str] = []
    updates: list[tuple[str, str]] = []
    for key in ws_keys:
        entry = packages.get(key)
        if not isinstance(entry, dict):
            errors.append(f"package-lock.json ({key}): missing (expected {expected})")
            continue
        current = str(entry.get("version", ""))
        if current != expected:
            updates.append((key, current))
    return errors, (lock_path, data, updates)


def check_changelog(expected: str) -> list[str]:
    """Verify ``CHANGELOG.md`` has no stale or misplaced ``(unreleased)`` headings."""
    path = REPO_ROOT / "CHANGELOG.md"
    if not path.exists():
        return []

    headings = _iter_changelog_headings(path.read_text(encoding="utf-8").splitlines())
    drift: list[str] = []
    seen: dict[Version, str] = {}
    unreleased: list[tuple[int, str]] = []
    for pos, (_, ver, is_unreleased) in enumerate(headings):
        parsed = Version(ver)
        if parsed in seen:
            drift.append(f"CHANGELOG.md: duplicate heading for {ver} (matches {seen[parsed]})")
        else:
            seen[parsed] = ver
        if is_unreleased:
            unreleased.append((pos, ver))

    if len(unreleased) > 1:
        names = ", ".join(ver for _, ver in unreleased)
        drift.append(f"CHANGELOG.md: multiple (unreleased) headings ({names})")

    expected_ver = Version(expected)
    for pos, ver in unreleased:
        if pos != 0:
            drift.append(f"CHANGELOG.md: '## {ver} (unreleased)' must be the top section")
        if Version(ver) <= expected_ver:
            drift.append(
                f"CHANGELOG.md: '## {ver} (unreleased)' must be newer than"
                f" current version {expected}"
            )
    return drift


def _plan_changelog_bump(
    expected: str,
) -> tuple[list[str], tuple[Path, str, list[str], int, str] | None]:
    """Validate and plan promoting the top ``## <ver> (unreleased)`` heading."""
    path = REPO_ROOT / "CHANGELOG.md"
    if not path.exists():
        return [], None

    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    headings = _iter_changelog_headings(lines)
    if not headings:
        return [], None

    first_idx, first_ver, is_unreleased = headings[0]
    target_ver = Version(expected)
    # Leave newer unreleased sections (e.g. a moved main or prerelease bump) untouched.
    if not is_unreleased or Version(first_ver) > target_ver:
        return [], None

    existing = {Version(ver) for _, ver, _ in headings[1:]}
    if target_ver in existing:
        return [f"CHANGELOG.md: heading for {expected} already exists"], None

    return [], (path, raw, lines, first_idx, lines[first_idx])


def _fail(header: str, lines: list[str]) -> int:
    print(header, file=sys.stderr)
    for line in lines:
        print(f"  {line}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", nargs="?", help="target version, e.g. 0.2.0")
    parser.add_argument("--check", metavar="VERSION", help="verify every package is at VERSION")
    parser.add_argument(
        "--check-current",
        action="store_true",
        help="verify every package matches the root version",
    )
    parser.add_argument("--dry-run", action="store_true", help="print changes, write nothing")
    args = parser.parse_args(argv)

    root_pyproject = REPO_ROOT / "pyproject.toml"
    expected = read_version(root_pyproject) if args.check_current else args.check or args.version
    if not expected:
        parser.error("a version, --check VERSION, or --check-current is required")
    if not VERSION_RE.match(expected):
        print(f"error: {expected!r} is not a valid version", file=sys.stderr)
        return 2

    lock_errors, lock_plan = _plan_package_lock(expected)
    if args.check or args.check_current:
        drift = [
            f"{p.relative_to(REPO_ROOT)}: {cur} (expected {expected})"
            for p in targets()
            if (cur := read_version(p)) != expected
        ]
        drift.extend(lock_errors)
        if lock_plan is not None:
            drift.extend(
                f"package-lock.json ({k}): {c} (expected {expected})" for k, c in lock_plan[2]
            )
        drift.extend(check_changelog(expected))
        if drift:
            return _fail("version drift detected:", drift)
        print(f"all packages at {expected}")
        return 0

    changelog_errors, changelog_plan = _plan_changelog_bump(expected)
    if pre_errors := [*lock_errors, *changelog_errors]:
        return _fail("version bump aborted:", pre_errors)

    for path in targets():
        if (current := read_version(path)) == expected:
            continue
        if not args.dry_run:
            write_version(path, expected)
        print(f"{path.relative_to(REPO_ROOT)}: {current} -> {expected}")

    if lock_plan is not None:
        lock_path, data, updates = lock_plan
        packages = data["packages"]
        assert isinstance(packages, dict)
        for key, current in updates:
            print(f"package-lock.json ({key}): {current} -> {expected}")
            if not args.dry_run:
                packages[key]["version"] = expected
        if updates and not args.dry_run:
            lock_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )

    if changelog_plan is not None:
        cl_path, raw, lines, idx, old_line = changelog_plan
        new_line = f"## {expected}"
        print(f"CHANGELOG.md: {old_line} -> {new_line}")
        if not args.dry_run:
            lines[idx] = new_line
            cl_path.write_text(
                "\n".join(lines) + ("\n" if raw.endswith("\n") else ""), encoding="utf-8"
            )

    if args.dry_run:
        print(f"(dry run — nothing written; target {expected})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
