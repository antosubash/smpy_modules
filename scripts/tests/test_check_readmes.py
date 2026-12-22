"""The root README's catalogue lists every package once, with a status."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_readmes

ROW = "| `modules/news` | `simple_module_news` | {status} | Articles |\n"


def _repo(root: Path, catalogue: str) -> int:
    package = root / "modules" / "news"
    package.mkdir(parents=True)
    (package / "pyproject.toml").write_text("", encoding="utf-8")
    (package / "README.md").write_text("# News\n\nInstall Usage " + "x" * 500, encoding="utf-8")
    (root / "README.md").write_text(catalogue, encoding="utf-8")
    return check_readmes.main(["--root", str(root)])


def test_a_listed_module_with_a_status_passes(tmp_path):
    assert _repo(tmp_path, ROW.format(status="Beta")) == 0


@pytest.mark.parametrize(
    ("catalogue", "message"),
    [
        ("", "0 catalogue rows for news"),
        (ROW.format(status="Beta") * 2, "2 catalogue rows for news"),
        (ROW.format(status="Great"), "news has no status"),
        ("| `modules/news` | x | Great | Not | Beta | yet |\n", "news has no status"),
        (ROW.format(status="Beta") + "| `modules/gone` | x | Beta | y |\n", "gone, which is not"),
    ],
)
def test_a_wrong_catalogue_fails(tmp_path, capsys, catalogue, message):
    assert _repo(tmp_path, catalogue) == 1
    assert message in capsys.readouterr().err
