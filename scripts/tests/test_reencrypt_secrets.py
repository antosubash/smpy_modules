"""``reencrypt_secrets.py`` rotates, upgrades and seals, all or nothing (#351),
and ``set_setting.py`` seals records' CAPTCHA and billing's Stripe secrets.

Most runs invoke ``main(argv)`` in-process against a private copy of a migrated
SQLite database, with ``SM_PROJECT_ROOT`` pointed at an empty directory so the
repo's ``.env`` supplies nothing; one smoke test executes the real CLI subprocess.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import reencrypt_support as rs
import reencrypt_test_support as rts
import set_setting


@pytest.fixture
def db(_migrated, tmp_path) -> Path:
    return rts.copy_db(_migrated, tmp_path)


@pytest.fixture(autouse=True)
def _isolate_providers():
    saved = rts.snapshot_providers()
    try:
        yield
    finally:
        rts.restore_providers(saved)


def test_targets_match_each_modules_constants():
    from sm_ai.core.constants import SECRET_FIELDS as AI
    from sm_billing.core.constants import SECRET_FIELDS as BILLING
    from sm_records.public_submissions.captcha_secret import FIELD as CAPTCHA_FIELD

    assert set(rs.TARGETS["sm_ai"]) == AI
    assert set(rs.TARGETS["sm_billing"]) == BILLING
    assert rs.TARGETS["sm_records"] == (CAPTCHA_FIELD,)


def test_dry_run_writes_nothing_and_prints_no_value(db, tmp_path):
    """CLI smoke test: invokes the real subprocess entry point and checks exit code + output."""
    rts.seed(db)
    before = rts.stored(db)
    result = rts.reencrypt_cli(db, tmp_path, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert rts.stored(db) == before
    out = result.stdout + result.stderr
    assert "4 secret(s) would be re-encrypted" in out
    for outcome in (rs.ROTATE, rs.UPGRADE, rs.SEAL):
        assert outcome in out
    assert "other.thing (system) (left untouched)" in out
    for value in [*rts.PLAIN.values(), *(v for v, _ in before.values())]:
        assert value not in out


def test_a_run_rotates_upgrades_and_seals_then_is_a_no_op(db, tmp_path, monkeypatch, capsys):
    rts.seed(db)
    result = rts.reencrypt(db, tmp_path, monkeypatch, capsys)
    assert result.returncode == 0, result.stderr
    assert "Re-encrypted 4 secret(s)" in result.stdout
    stored = rts.stored(db)
    for key, plain in rts.PLAIN.items():
        assert rts.decrypt(key, stored[key], rts.NEW) == plain, "opens under the new key alone"
    assert stored[rts.CAPTCHA_KEY][1] == "json"
    assert stored["other.thing"][0] == "enc:v2:not-ours"
    again = rts.reencrypt(db, tmp_path, monkeypatch, capsys, previous=None)
    assert again.returncode == 0, again.stderr
    assert "Nothing to re-encrypt" in again.stdout
    assert rts.stored(db) == stored


def test_one_unreadable_row_writes_nothing(db, tmp_path, monkeypatch, capsys):
    rts.seed(db)
    rts.put(db, "sm_ai.embedding_api_key", rts.crypto("sm_ai", "a-lost-key").encrypt_value("x"))
    before = rts.stored(db)
    result = rts.reencrypt(db, tmp_path, monkeypatch, capsys)
    assert result.returncode == 1
    assert "sm_ai.embedding_api_key (system)" in result.stdout
    assert "nothing was written" in result.stderr
    assert rts.stored(db) == before


def test_no_seal_plaintext_keeps_plaintext(db, tmp_path, monkeypatch, capsys):
    rts.put(db, rts.SMTP_KEY, rts.PLAIN[rts.SMTP_KEY])
    result = rts.reencrypt(db, tmp_path, monkeypatch, capsys, "--no-seal-plaintext")
    assert result.returncode == 0, result.stderr
    assert rs.PLAINTEXT_KEPT in result.stdout
    assert rts.stored(db)[rts.SMTP_KEY][0] == rts.PLAIN[rts.SMTP_KEY]


def test_a_malformed_previous_refuses_before_writing(db, tmp_path, monkeypatch, capsys):
    """Even when every row opens with the current key, so none would need it."""
    rts.put(db, rts.SMTP_KEY, rts.PLAIN[rts.SMTP_KEY])
    before = rts.stored(db)
    result = rts.reencrypt(db, tmp_path, monkeypatch, capsys, previous='["leaky-old-key"')
    assert result.returncode == 1
    assert "SM_SECRET_KEY_PREVIOUS" in result.stderr
    assert "leaky-old-key" not in result.stdout + result.stderr
    assert rts.stored(db) == before


def test_refuses_without_a_provisioned_key(db, tmp_path, monkeypatch, capsys):
    rts.seed(db)
    before = rts.stored(db)
    result = rts.reencrypt(db, tmp_path, monkeypatch, capsys, key=None)
    assert result.returncode != 0
    assert "no secret key provisioned" in result.stderr
    assert rts.stored(db) == before


def test_a_module_that_is_not_installed_is_an_error(monkeypatch):
    monkeypatch.setattr(rs, "crypto_for", lambda package: None)
    row = rs.Row("system", "", rts.AI_KEY, "enc:v2:x", "string")
    assert rs.plan_row(row).outcome == rs.NOT_INSTALLED
    assert rs.NOT_INSTALLED in rs.ERRORS


def test_a_json_null_is_empty_not_an_error():
    row = rs.Row("system", "", rts.CAPTCHA_KEY, "null", "json")
    assert rs.plan_row(row).outcome == rs.EMPTY


@pytest.mark.parametrize(
    "field", [rts.CAPTCHA_KEY, rts.BILLING_KEY, "sm_billing.stripe_webhook_secret"]
)
def test_set_setting_stores_secrets_encrypted(db, tmp_path, monkeypatch, capsys, field):
    package, name = field.split(".")
    plain = "secret-from-headless-script"
    result = rts.run_in_process(
        db,
        tmp_path,
        monkeypatch,
        capsys,
        set_setting.main,
        package,
        name,
        json.dumps(plain),
        previous=None,
    )
    assert result.returncode == 0, result.stderr
    assert plain not in result.stdout
    stored = rts.stored(db)[field]
    assert stored[1] == "json" and plain not in stored[0]
    assert rts.decrypt(field, stored, rts.NEW) == plain


def test_a_missing_secret_is_one_check_before_planning():
    """``run`` checks the current secret once, not per row: ``check_secret`` raises first."""
    rs.install_secret("")
    try:
        with pytest.raises(RuntimeError, match=r"(?i)secret"):
            rs.check_secret()
    finally:
        rs.install_secret(rts.NEW)
    rs.check_secret()


def test_a_fresh_database_has_nothing_to_re_encrypt(tmp_path, monkeypatch, capsys):
    result = rts.reencrypt(tmp_path / "fresh.db", tmp_path, monkeypatch, capsys)
    assert result.returncode == 0, result.stderr
    assert "Nothing to re-encrypt" in result.stdout


def test_an_orphaned_row_is_not_installed_whatever_it_holds(monkeypatch):
    monkeypatch.setattr(rs, "crypto_for", lambda package: None)
    for value, value_type in (("", "string"), ("[1]", "json"), ("null", "json")):
        row = rs.Row("system", "", rts.AI_KEY, value, value_type)
        assert rs.plan_row(row).outcome == rs.NOT_INSTALLED


def test_decrypt_rejects_old_key_and_runner_restores_env(db, tmp_path, monkeypatch, capsys):
    """Post-rotation decrypt disables previous keys, and caller env survives run_in_process."""
    import os

    from sm_ai.contracts.errors import AiKeyUnreadableError

    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", "caller-sentinel")
    monkeypatch.setenv("SM_DATABASE_URL", "sqlite+aiosqlite:///caller-sentinel.db")
    stale = rts.crypto("sm_ai", rts.OLD).encrypt_value("old-only")
    result = rts.reencrypt(db, tmp_path, monkeypatch, capsys)
    assert result.returncode == 0, result.stderr
    assert os.environ["SM_SECRET_KEY_PREVIOUS"] == "caller-sentinel"
    assert os.environ["SM_DATABASE_URL"] == "sqlite+aiosqlite:///caller-sentinel.db"
    with pytest.raises(AiKeyUnreadableError):
        rts.decrypt(rts.AI_KEY, (stale, "string"), rts.NEW)


def test_run_in_process_restores_attached_provider_liveness(db, tmp_path, monkeypatch, capsys):
    """Restoring ``_secret_provider`` without ``_attached`` would resurrect a dead app provider."""
    billing = rs.crypto_for("sm_billing")
    assert billing is not None
    saved = rts.snapshot_providers()
    try:
        billing.attach_app(lambda: rts.OLD, alive=lambda: False)
        assert billing.has_secret_provider() is False
        attached_before = billing._attached
        result = rts.reencrypt(db, tmp_path, monkeypatch, capsys)
        assert result.returncode == 0, result.stderr
        assert billing._attached == attached_before
        assert billing.has_secret_provider() is False
    finally:
        rts.restore_providers(saved)


def test_run_in_process_isolates_dotenv_previous_cache(db, tmp_path, monkeypatch, capsys):
    """Different project roots with ``previous=None`` must not share cached ``_dotenv_previous``."""
    ai = rs.crypto_for("sm_ai")
    assert ai is not None
    observed: list[str] = []

    def inspect_dotenv(_argv: list[str]) -> int:
        observed.append(ai._dotenv_previous())
        return 0

    root_a = tmp_path / "root-a"
    root_b = tmp_path / "root-b"
    for root, prev in ((root_a, "prev-a"), (root_b, "prev-b")):
        root.mkdir()
        (root / ".env").write_text(f'SM_SECRET_KEY_PREVIOUS="{prev}"\n', encoding="utf-8")
        rts.run_in_process(
            db, tmp_path, monkeypatch, capsys, inspect_dotenv, previous=None, project_root=root
        )
    assert observed == ["prev-a", "prev-b"]
