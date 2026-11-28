"""Resolve CI module shards and recognize documentation-only changes."""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXPLICIT_BUCKETS = {
    "records": ["records"],
    "events": ["events"],
    "images": ["images"],
    "newsletter": ["newsletter"],
}


def module_buckets(root: Path = REPO) -> dict[str, list[str]]:
    """Partition module directories, rejecting stale or overlapping explicit entries."""
    modules = {path.name for path in (root / "modules").iterdir() if path.is_dir()}
    buckets = {name: list(names) for name, names in EXPLICIT_BUCKETS.items()}
    assigned: set[str] = set()
    for names in buckets.values():
        for name in names:
            if name not in modules:
                raise ValueError(f"Explicit module does not exist: {name}")
            if name in assigned:
                raise ValueError(f"Module appears in multiple buckets: {name}")
            assigned.add(name)
    buckets["core"] = sorted(modules - assigned)
    return buckets


def _is_shared_registry_test(path: Path) -> bool:
    """Keep tests that register into a shared collection-time registry (e.g. @covers) together."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    return "@covers(" in text or "isolation_support" in text


def _split_test_files(module_root: Path, half: str) -> list[str]:
    files = sorted(path for path in (module_root / "tests").rglob("test_*.py") if path.is_file())
    pinned = [path for path in files if _is_shared_registry_test(path)]
    rest = [path for path in files if path not in pinned]
    # Balance counts by putting the first len(pinned) unpinned files in shard 2,
    # then alternating the rest.
    head = rest[: len(pinned)]
    tail = rest[len(pinned) :]
    chosen = pinned + tail[0::2] if half == "1" else head + tail[1::2]
    return [str(path.relative_to(module_root)) for path in sorted(chosen)]


def postgres_bucket(bucket: str, root: Path = REPO) -> tuple[list[str], list[str]]:
    """Resolve module names and optional module-relative pytest file arguments."""
    buckets = module_buckets(root)
    if bucket in buckets:
        return buckets[bucket], []
    module, _, half = bucket.rpartition("-")
    if module in ("records", "events") and half in ("1", "2"):
        selected = _split_test_files(root / "modules" / module, half)
        if not selected:
            raise ValueError(f"No test files in bucket: {bucket}")
        return [module], selected
    raise ValueError(f"Unknown bucket: {bucket}")


def is_docs_only(paths: Sequence[str]) -> bool:
    """Match the checkout-free changes job's documentation rule."""
    return bool(paths) and all(
        path.endswith(".md") or path.startswith(("docs/", ".agents/")) or path == "CHANGELOG.md"
        for path in paths
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--suite", choices=["postgres"])
    mode.add_argument("--docs-only", action="store_true")
    parser.add_argument("--run", action="store_true", help="Run the bucket's Postgres tests")
    parser.add_argument("bucket", nargs="?")
    args = parser.parse_args(argv)
    if args.docs_only:
        if args.bucket or args.run:
            parser.error("--docs-only does not accept a bucket or --run")
        print(str(is_docs_only(sys.stdin.read().splitlines())).lower())
        return
    try:
        names, files = postgres_bucket(args.bucket or "", REPO)
    except ValueError as exc:
        parser.error(str(exc))
    if args.run:
        env = os.environ.copy()
        if files:
            env["PYTEST_ADDOPTS"] = f"{env.get('PYTEST_ADDOPTS', '')} {shlex.join(files)}".strip()
        result = subprocess.run(
            [str(REPO / "scripts/pytest_modules_pg.sh"), *names], cwd=REPO, env=env, check=False
        )
        raise SystemExit(result.returncode)
    print(" ".join(names))


if __name__ == "__main__":
    main()
