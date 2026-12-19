"""Downgrade of ``a7c4e91f2b30`` succeeds even when caption step rows exist."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BEFORE = "9c4e7a2b1d80"
REVISION = "a7c4e91f2b30"


def _alembic(db: Path, *args: str) -> None:
    env = {
        **os.environ,
        "SM_DATABASE_URL": f"sqlite+aiosqlite:///{db}",
    }
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(REPO / "host/alembic.ini"), *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"alembic {args} failed:\n{res.stdout}\n{res.stderr}"


def test_downgrade_removes_caption_rows_and_preserves_prompt_rows(tmp_path: Path) -> None:
    db = tmp_path / "caption_mig.db"
    _alembic(db, "upgrade", REVISION)

    cid = uuid.uuid4().hex
    iid = uuid.uuid4().hex
    pid = uuid.uuid4().hex
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO images_collection "
            "(id, tenant_id, slug, name, owner_id, visibility, pipeline_config, group_roles, "
            "image_count, located_count, map_image_count, map_generation, map_changes, "
            "map_built_changes, map_urgent_mark, protect_originals, is_deleted) "
            "VALUES (?, 'default', 'pub', 'Pub', 'owner', 'public', '{}', '[]', "
            "0, 0, 0, 0, 0, 0, 0, 0, 0)",
            (cid,),
        )
        conn.execute(
            "INSERT INTO images_image "
            "(id, tenant_id, collection_id, storage_key, display_generation, "
            "processing_generation, processed_generation, storage_bytes, display_bytes, "
            "filename, content_type, size_bytes, is_deleted) "
            "VALUES (?, 'default', ?, 'k', 0, 1, 1, 0, 0, 'a.jpg', 'image/jpeg', 10, 0)",
            (iid, cid),
        )
        conn.execute(
            "INSERT INTO images_prompt "
            "(id, tenant_id, collection_id, name, scope, instruction, auto_run, revision) "
            "VALUES (?, 'default', ?, 'count', 'image', 'count', 0, 1)",
            (pid, cid),
        )
        conn.execute(
            "INSERT INTO images_prompt_result "
            "(tenant_id, prompt_id, step, image_id, status, review_status, history) "
            "VALUES ('default', ?, NULL, ?, 'completed', 'unreviewed', '[]')",
            (pid, iid),
        )
        conn.execute(
            "INSERT INTO images_prompt_result "
            "(tenant_id, prompt_id, step, image_id, status, review_status, history) "
            "VALUES ('default', NULL, 'caption', ?, 'completed', 'accepted', '[]')",
            (iid,),
        )
        conn.commit()

    _alembic(db, "downgrade", BEFORE)

    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT prompt_id FROM images_prompt_result").fetchall()
        assert rows == [(pid,)]
        cols = {row[1]: row for row in conn.execute("PRAGMA table_info(images_prompt_result)")}
        assert "step" not in cols
        assert cols["prompt_id"][3] == 1  # notnull == 1

    _alembic(db, "upgrade", REVISION)
