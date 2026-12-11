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

REPO_ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(
    r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:[-.]?(?P<pre>a|b|rc|alpha|beta)(?P<pre_num>\d*))?$"
)
CHANGELOG_HEADING_RE = re.compile(
    r"^## (?P<version>\d+\.\d+\.\d+(?:[-.]?(?:a|b|rc|alpha|beta)\d*)?)"
    r"(?P<unreleased>\s+\(unreleased\))?\s*$"
)
_PRE_RANK = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2, None: 3}


def _root_pyproject() -> Path:
    return REPO_ROOT / "pyproject.toml"


def _package_lock() -> Path:
    return REPO_ROOT / "package-lock.json"


def _changelog() -> Path:
    return REPO_ROOT / "CHANGELOG.md"


def _version_key(version: str) -> tuple[int, int, int, int, int]:
    match = VERSION_RE.match(version)
    if not match:
        raise ValueError(f"invalid version: {version!r}")
    pre = match.group("pre")
    pre_num = int(match.group("pre_num") or 0) if pre is not None else 0
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
        _PRE_RANK[pre],
        pre_num,
    )


def targets() -> list[Path]:
    """Every manifest carrying this repo's lockstep version."""
    modules = REPO_ROOT / "modules"
    return [
        _root_pyproject(),
        *sorted(modules.glob("*/pyproject.toml")),
        *sorted(modules.glob("*/package.json")),
    ]


def _workspace_keys() -> list[str]:
    modules = REPO_ROOT / "modules"
    return [
        p.parent.relative_to(REPO_ROOT).as_posix()
        for p in sorted(modules.glob("*/package.json"))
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


def sync_package_lock(expected: str, *, checking: bool, dry_run: bool) -> list[str]:
    """Check or update workspace package versions in ``package-lock.json``."""
    lock_path = _package_lock()
    if not lock_path.exists():
        return []
    data = json.loads(lock_path.read_text(encoding="utf-8"))
    packages = data.get("packages")
    if not isinstance(packages, dict):
        return ["package-lock.json: missing 'packages' object"] if checking else []

    drift: list[str] = []
    changed = False
    for key in _workspace_keys():
        entry = packages.get(key)
        if not isinstance(entry, dict):
            if checking:
                drift.append(f"package-lock.json ({key}): missing (expected {expected})")
            continue
        current = str(entry.get("version", ""))
        if current == expected:
            continue
        if checking:
            drift.append(f"package-lock.json ({key}): {current} (expected {expected})")
        else:
            print(f"package-lock.json ({key}): {current} -> {expected}")
            if not dry_run:
                entry["version"] = expected
                changed = True

    if changed:
        lock_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return drift


def check_changelog(expected: str) -> list[str]:
    """Verify ``CHANGELOG.md`` has no stale or misplaced ``(unreleased)`` headings."""
    path = _changelog()
    if not path.exists():
        return []

    headings: list[tuple[int, str, bool]] = []
    for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        match = CHANGELOG_HEADING_RE.match(line)
        if match:
            headings.append((idx, match.group("version"), bool(match.group("unreleased"))))

    drift: list[str] = []
    seen: set[str] = set()
    unreleased: list[tuple[int, str]] = []
    for pos, (_, ver, is_unreleased) in enumerate(headings):
        if ver in seen:
            drift.append(f"CHANGELOG.md: duplicate heading for {ver}")
        seen.add(ver)
        if is_unreleased:
            unreleased.append((pos, ver))

    if len(unreleased) > 1:
        names = ", ".join(ver for _, ver in unreleased)
        drift.append(f"CHANGELOG.md: multiple (unreleased) headings ({names})")

    expected_key = _version_key(expected)
    for pos, ver in unreleased:
        if pos != 0:
            drift.append(f"CHANGELOG.md: '## {ver} (unreleased)' must be the top section")
        if _version_key(ver) <= expected_key:
            drift.append(
                f"CHANGELOG.md: '## {ver} (unreleased)' must be newer than"
                f" current version {expected}"
            )
    return drift


def bump_changelog(expected: str, *, dry_run: bool) -> None:
    """Promote the top ``## <ver> (unreleased)`` heading to ``## <expected>``."""
    path = _changelog()
    if not path.exists():
        return

    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    first_match: tuple[int, str, bool] | None = None
    existing_versions: set[str] = set()
    for idx, line in enumerate(lines):
        match = CHANGELOG_HEADING_RE.match(line)
        if not match:
            continue
        ver = match.group("version")
        is_unreleased = bool(match.group("unreleased"))
        if first_match is None:
            first_match = (idx, ver, is_unreleased)
        else:
            existing_versions.add(ver)

    if first_match is None or not first_match[2] or expected in existing_versions:
        return

    idx = first_match[0]
    old_line = lines[idx]
    new_line = f"## {expected}"
    print(f"CHANGELOG.md: {old_line} -> {new_line}")
    if not dry_run:
        lines[idx] = new_line
        trailing = "\n" if raw.endswith("\n") else ""
        path.write_text("\n".join(lines) + trailing, encoding="utf-8")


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

    expected = read_version(_root_pyproject()) if args.check_current else args.check or args.version

    if not expected:
        parser.error("a version, --check VERSION, or --check-current is required")
    if not VERSION_RE.match(expected):
        print(f"error: {expected!r} is not a valid version", file=sys.stderr)
        return 2

    checking = bool(args.check or args.check_current)
    drift: list[str] = []

    for path in targets():
        rel = path.relative_to(REPO_ROOT)
        current = read_version(path)
        if current == expected:
            continue
        if checking:
            drift.append(f"{rel}: {current} (expected {expected})")
        elif args.dry_run:
            print(f"{rel}: {current} -> {expected}")
        else:
            write_version(path, expected)
            print(f"{rel}: {current} -> {expected}")

    drift.extend(sync_package_lock(expected, checking=checking, dry_run=args.dry_run))
    if checking:
        drift.extend(check_changelog(expected))
    else:
        bump_changelog(expected, dry_run=args.dry_run)

    if drift:
        print("version drift detected:", file=sys.stderr)
        for line in drift:
            print(f"  {line}", file=sys.stderr)
        return 1

    if checking:
        print(f"all packages at {expected}")
    elif args.dry_run:
        print(f"(dry run — nothing written; target {expected})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
