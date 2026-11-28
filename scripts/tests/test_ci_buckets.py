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
    assert buckets["images"] == ["images"]
    assert buckets["newsletter"] == ["newsletter"]


@pytest.mark.parametrize("module", ["records", "events"])
def test_split_buckets_partition_all_test_files(module):
    module_root = REPO / "modules" / module
    expected = {
        str(path.relative_to(module_root))
        for path in (module_root / "tests").rglob("test_*.py")
        if path.is_file()
    }
    names1, files1 = ci_buckets.postgres_bucket(f"{module}-1")
    names2, files2 = ci_buckets.postgres_bucket(f"{module}-2")
    assert names1 == names2 == [module]
    assert files1 and files2
    assert len(files1 + files2) == len(expected)
    assert set(files1).isdisjoint(files2)
    assert set(files1 + files2) == expected
    assert abs(len(files1) - len(files2)) <= 1


@pytest.mark.parametrize("module", ["records", "events"])
def test_split_buckets_use_sorted_round_robin(tmp_path, module):
    for name in ["records", "events", "images", "newsletter"]:
        (tmp_path / "modules" / name).mkdir(parents=True)
    tests = tmp_path / "modules" / module / "tests"
    (tests / "nested").mkdir(parents=True)
    for name in [
        "test_z.py",
        "test_c.py",
        "test_a.py",
        "test_b.py",
        "nested/test_d.py",
        "helper.py",
    ]:
        (tests / name).touch()
    assert ci_buckets.postgres_bucket(f"{module}-1", tmp_path) == (
        [module],
        ["tests/nested/test_d.py", "tests/test_b.py", "tests/test_z.py"],
    )
    assert ci_buckets.postgres_bucket(f"{module}-2", tmp_path) == (
        [module],
        ["tests/test_a.py", "tests/test_c.py"],
    )


def test_new_module_automatically_joins_sorted_core(tmp_path):
    for name in ["records", "events", "images", "newsletter", "orders", "ai"]:
        (tmp_path / "modules" / name).mkdir(parents=True)
    (tmp_path / "modules" / "README.md").write_text("Not a module")
    buckets = ci_buckets.module_buckets(tmp_path)
    assert buckets["core"] == ["ai", "orders"]


def test_empty_split_rejected_instead_of_running_whole_module(tmp_path):
    for name in ["records", "events", "images", "newsletter"]:
        (tmp_path / "modules" / name).mkdir(parents=True)
    with pytest.raises(ValueError, match="No test files"):
        ci_buckets.postgres_bucket("records-1", tmp_path)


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
    [
        ("records-1", "records"),
        ("events-2", "events"),
        ("images", "images"),
        ("newsletter", "newsletter"),
    ],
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
    "bucket,expected",
    [
        ("records-2", ["records", "-x tests/test_b.py"]),
        ("images", ["images", "-x"]),
        ("core", ["ai", "orders", "-x"]),
    ],
)
def test_cli_run_passes_selection_and_preserves_exit_status(
    tmp_path, monkeypatch, capfd, bucket, expected
):
    for name in ["records", "events", "images", "newsletter", "orders", "ai"]:
        (tmp_path / "modules" / name).mkdir(parents=True)
    tests = tmp_path / "modules" / "records" / "tests"
    tests.mkdir()
    for name in ["test_c.py", "test_a.py", "test_b.py"]:
        (tests / name).touch()
    runner = tmp_path / "scripts" / "pytest_modules_pg.sh"
    runner.parent.mkdir()
    runner.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@" "$PYTEST_ADDOPTS"\nexit 7\n')
    runner.chmod(0o755)
    monkeypatch.setattr(ci_buckets, "REPO", tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")
    with pytest.raises(SystemExit) as exc:
        ci_buckets.main(["--suite", "postgres", "--run", bucket])
    assert exc.value.code == 7
    assert capfd.readouterr().out.splitlines() == expected


@pytest.mark.parametrize(
    "args",
    [
        ["--suite", "unknown", "records"],
        ["--suite", "python", "records"],
        ["--suite", "postgres", "nope"],
        ["--suite", "postgres", "records-3"],
        ["--suite", "postgres"],
        ["--docs-only", "--run"],
        ["--docs-only", "records"],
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


def test_records_covers_tests_stay_in_shard_one():
    _, shard1 = ci_buckets.postgres_bucket("records-1")
    _, shard2 = ci_buckets.postgres_bucket("records-2")
    root = REPO / "modules" / "records"
    covers_files = {
        str(p.relative_to(root))
        for p in (root / "tests").rglob("test_*.py")
        if "@covers(" in p.read_text(encoding="utf-8", errors="ignore")
    }
    assert covers_files
    assert covers_files <= set(shard1)
    assert covers_files.isdisjoint(shard2)
