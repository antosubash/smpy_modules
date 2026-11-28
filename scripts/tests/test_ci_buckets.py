"""CI buckets cover every module, and documentation changes skip only heavy jobs."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ci_buckets

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ci_buckets.py"


def test_buckets_partition_all_modules():
    buckets = ci_buckets.module_buckets()
    names = [name for bucket in buckets.values() for name in bucket]
    assert len(names) == len(set(names))
    assert set(names) == {path.name for path in (REPO / "modules").iterdir() if path.is_dir()}
    assert buckets["records"] == ["records"]
    assert buckets["events"] == ["events"]
    assert buckets["images-newsletter"] == ["images", "newsletter"]


def test_new_module_automatically_joins_sorted_core(tmp_path):
    for name in ["records", "events", "images", "newsletter", "orders", "ai"]:
        (tmp_path / "modules" / name).mkdir(parents=True)
    (tmp_path / "modules" / "README.md").write_text("Not a module")
    buckets = ci_buckets.module_buckets(tmp_path)
    assert buckets["core"] == ["ai", "orders"]


def test_missing_explicit_module_rejected(tmp_path):
    (tmp_path / "modules" / "events").mkdir(parents=True)
    with pytest.raises(ValueError, match="records"):
        ci_buckets.module_buckets(tmp_path)


def test_overlapping_explicit_buckets_rejected(monkeypatch):
    monkeypatch.setitem(ci_buckets.EXPLICIT_BUCKETS, "events", ["records"])
    with pytest.raises(ValueError, match="multiple buckets"):
        ci_buckets.module_buckets()


@pytest.mark.parametrize(
    "paths,expected",
    [
        ([], False),
        (["README.md", "docs/image.png", ".agents/rules/config", "CHANGELOG.md"], True),
        (["README.md", "modules/records/records/core.py"], False),
        ([".github/workflows/ci.yml"], False),
        (["modules/records/README.md"], True),
        (["docs-like/code.py", ".agents-like/code.py"], False),
        (["README.MD"], False),
    ],
)
def test_is_docs_only(paths, expected):
    assert ci_buckets.is_docs_only(paths) is expected


@pytest.mark.parametrize(
    "bucket,expected",
    [("records", "records"), ("images-newsletter", "images newsletter")],
)
def test_cli_suite(bucket, expected):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--suite", "postgres", bucket],
        cwd=REPO.parent,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == expected


@pytest.mark.parametrize(
    "args",
    [
        ["--suite", "unknown", "records"],
        ["--suite", "python", "records"],
        ["--suite", "postgres", "nope"],
    ],
)
def test_cli_rejects_unknown_suite_or_bucket(args):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert result.stderr


@pytest.mark.parametrize(
    "paths,expected",
    [("", "false"), ("README.md\ndocs/image.png\n", "true"), ("README.md\ncode.py\n", "false")],
)
def test_cli_docs_only(paths, expected):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--docs-only"],
        input=paths,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == expected
