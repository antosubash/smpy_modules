"""Resolve CI module shards and recognize documentation-only changes."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXPLICIT_BUCKETS = {
    "records": ["records"],
    "events": ["events"],
    "images-newsletter": ["images", "newsletter"],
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


def is_docs_only(paths: Sequence[str]) -> bool:
    """Match the checkout-free changes job's documentation rule."""
    return bool(paths) and all(
        path.endswith(".md")
        or path.startswith(("docs/", ".agents/"))
        or path == "CHANGELOG.md"
        for path in paths
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--suite", choices=["postgres"])
    mode.add_argument("--docs-only", action="store_true")
    parser.add_argument("bucket", nargs="?")
    args = parser.parse_args(argv)
    if args.docs_only:
        if args.bucket:
            parser.error("--docs-only does not accept a bucket")
        print(str(is_docs_only(sys.stdin.read().splitlines())).lower())
        return
    try:
        buckets = module_buckets()
        if args.bucket not in buckets:
            raise ValueError(f"Unknown bucket: {args.bucket}")
    except ValueError as exc:
        parser.error(str(exc))
    print(" ".join(buckets[args.bucket]))


if __name__ == "__main__":
    main()
