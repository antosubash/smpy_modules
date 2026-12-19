"""Migration copies retain the head stamp and cannot leak writes to other tests."""

import sqlite3
from contextlib import closing

import pytest


@pytest.mark.parametrize("copy_number", [1, 2])
def test_migrated_copy_is_private(migrated_db, migrated_sqlite_template, copy_number):
    with closing(sqlite3.connect(migrated_db)) as db, db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchall()
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name = 'fixture_private_write'"
        ).fetchall()
        db.execute("CREATE TABLE fixture_private_write (id INTEGER)")
        db.execute("INSERT INTO fixture_private_write VALUES (?)", (copy_number,))
    with closing(sqlite3.connect(migrated_sqlite_template)) as template:
        assert not template.execute(
            "SELECT name FROM sqlite_master WHERE name = 'fixture_private_write'"
        ).fetchall()
