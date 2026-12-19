"""Shared SQLite, crypto provider, and runner helpers for re-encryption tests."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from base64 import urlsafe_b64encode
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet

REPO = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = str(REPO / "scripts")
_TESTS_DIR = str(Path(__file__).resolve().parent)
for _path in (_SCRIPTS_DIR, _TESTS_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import reencrypt_secrets  # noqa: E402
import reencrypt_support as rs  # noqa: E402

OLD, NEW = "the-old-secret-key", "the-new-secret-key"
AI_KEY, BILLING_KEY = "sm_ai.chat_api_key", "sm_billing.stripe_secret_key"
SMTP_KEY = "sm_newsletter.smtp_password"
CAPTCHA_KEY = "sm_records.public_submissions_captcha_secret"
PLAIN = {AI_KEY: "sk-ant-1", BILLING_KEY: "sk_test_1", SMTP_KEY: "smtp-pw", CAPTCHA_KEY: "cap-1"}
_NO_ATTR: Any = object()


def copy_db(migrated: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "host.db"
    shutil.copy2(migrated, copy)
    return copy


def crypto(package: str, secret: str):
    module = rs.crypto_for(package)
    assert module is not None
    module.set_secret_provider(lambda: secret)
    return module


def snapshot_providers() -> list[tuple[Any, Any, Any]]:
    saved: list[tuple[Any, Any, Any]] = []
    for package in rs.packages():
        module = rs.crypto_for(package)
        if module is not None:
            saved.append((module, module._secret_provider, getattr(module, "_attached", _NO_ATTR)))
    return saved


def restore_providers(saved: list[tuple[Any, Any, Any]]) -> None:
    for module, provider, attached in saved:
        module._secret_provider = provider
        if attached is not _NO_ATTR:
            module._attached = attached


def clear_dotenv_caches() -> None:
    for package in rs.packages():
        module = rs.crypto_for(package)
        if module is None:
            continue
        helper = getattr(module, "_dotenv_previous", None)
        if helper is not None and hasattr(helper, "cache_clear"):
            helper.cache_clear()


def v1(plain: str, secret: str) -> str:
    key = urlsafe_b64encode(sha256(secret.encode()).digest())
    return "enc:v1:" + Fernet(key).encrypt(plain.encode()).decode()


def put(db: Path, key: str, value: str, value_type: str = "string") -> None:
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO settings_setting (scope, scope_id, key, value, value_type) "
            "VALUES ('system', '', ?, ?, ?)",
            (key, value, value_type),
        )


def stored(db: Path) -> dict[str, tuple[str, str]]:
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT key, value, value_type FROM settings_setting").fetchall()
    return {key: (value, value_type) for key, value, value_type in rows}


def _project_root(tmp_path: Path) -> Path:
    root = tmp_path / "project"  # the host's templates, but no .env
    if not root.exists():
        root.mkdir()
        (root / "host").symlink_to(REPO / "host")
    return root


def build_env(
    db: Path,
    tmp_path: Path,
    *,
    previous: str | None = OLD,
    key: str | None = NEW,
    project_root: Path | None = None,
) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SM_SECRET_KEY")}
    env |= {
        "SM_DATABASE_URL": f"sqlite+aiosqlite:///{db}",
        "SM_ENVIRONMENT": "testing",
        "SM_PROJECT_ROOT": str(project_root or _project_root(tmp_path)),
    }
    if key is not None:
        env["SM_SECRET_KEY"] = key
    if previous is not None:
        env["SM_SECRET_KEY_PREVIOUS"] = previous
    return env


def reencrypt_cli(
    db: Path,
    tmp_path: Path,
    *flags: str,
    previous: str | None = OLD,
    key: str | None = NEW,
):
    return subprocess.run(
        [sys.executable, "scripts/reencrypt_secrets.py", *flags],
        cwd=REPO,
        env=build_env(db, tmp_path, previous=previous, key=key),
        capture_output=True,
        text=True,
        check=False,
    )


def run_in_process(
    db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    main_fn,
    *args: str,
    previous: str | None = OLD,
    key: str | None = NEW,
    project_root: Path | None = None,
):
    del monkeypatch  # Kept in caller signatures for drop-in parity; env is strictly scoped here.
    env = build_env(db, tmp_path, previous=previous, key=key, project_root=project_root)
    saved = snapshot_providers()
    extra_err = ""
    with pytest.MonkeyPatch.context() as mp:
        for name in [k for k in os.environ if k.startswith("SM_SECRET_KEY")]:
            mp.delenv(name, raising=False)
        for name, value in env.items():
            mp.setenv(name, value)
        clear_dotenv_caches()
        try:
            try:
                rc = main_fn(list(args))
            except SystemExit as exc:
                if exc.code is None:
                    rc = 0
                elif isinstance(exc.code, int):
                    rc = exc.code
                else:
                    rc = 1
                    extra_err = str(exc.code)
        finally:
            restore_providers(saved)
            clear_dotenv_caches()
    out = capsys.readouterr()
    return SimpleNamespace(returncode=rc, stdout=out.out, stderr=out.err + extra_err)


def reencrypt(db: Path, tmp_path: Path, monkeypatch, capsys, *flags: str, **kw):
    return run_in_process(db, tmp_path, monkeypatch, capsys, reencrypt_secrets.main, *flags, **kw)


def seed(db: Path) -> None:
    """One row of each kind: a v2 under the old key, a v1, plaintext (string and json)."""
    put(db, AI_KEY, crypto("sm_ai", OLD).encrypt_value(PLAIN[AI_KEY]))
    put(db, BILLING_KEY, v1(PLAIN[BILLING_KEY], OLD))
    put(db, SMTP_KEY, PLAIN[SMTP_KEY])
    put(db, CAPTCHA_KEY, json.dumps(PLAIN[CAPTCHA_KEY]), "json")
    put(db, "other.thing", "enc:v2:not-ours")


def decrypt_value_only(package: str, value: str, field: str, secret: str) -> str:
    """Decrypt using ``secret`` alone, disabling env and dotenv previous-key fallbacks."""
    saved = snapshot_providers()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SM_SECRET_KEY_PREVIOUS", "")
        clear_dotenv_caches()
        try:
            return crypto(package, secret).decrypt_value(value, field)
        finally:
            restore_providers(saved)
            clear_dotenv_caches()


def decrypt(key: str, row: tuple[str, str], secret: str) -> str:
    package, _, field = key.partition(".")
    value = json.loads(row[0]) if row[1] == "json" else row[0]
    assert value.startswith("enc:v2:"), key
    return decrypt_value_only(package, value, field, secret)
