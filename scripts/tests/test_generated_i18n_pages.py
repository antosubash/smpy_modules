"""Framework-generated key types are the sole non-page output allowed in pages/."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_rules


def test_framework_key_output_is_allowed_but_a_helper_still_fails(tmp_path):
    pages = tmp_path / "modules/events/sm_events/pages"
    pages.mkdir(parents=True)
    (pages / "i18n.generated.ts").write_text("export const keys = {};\n")
    assert check_rules.check_pages(tmp_path) == []
    (pages / "helper.ts").write_text("export const helper = 1;\n")
    errors = check_rules.check_pages(tmp_path)
    assert len(errors) == 1 and "helper.ts" in errors[0]
