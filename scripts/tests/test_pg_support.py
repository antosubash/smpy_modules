"""The shared harness caches schema work without sharing test data or loops."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table, event, text
from sqlalchemy.exc import IntegrityError


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.delenv("SM_TEST_DATABASE_URL", raising=False)
    monkeypatch.delenv("RECORDS_TEST_URL", raising=False)
    path = Path(__file__).resolve().parents[2] / "tests/pg_support.py"
    spec = importlib.util.spec_from_file_location("harness_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sqlite_template_keeps_seed_rows_but_not_test_writes_across_loops(harness):
    metadata = MetaData()
    parent = Table("parent", metadata, Column("id", Integer, primary_key=True))
    Table(
        "child",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("parent_id", ForeignKey(parent.c.id)),
    )
    builds = []

    @event.listens_for(metadata, "after_create")
    def seed(_metadata, conn, **_kwargs):
        builds.append(1)
        conn.execute(parent.insert().values(id=1))

    async def exercise():
        state = await harness.make_db_state(metadata)
        try:
            async with state.engine.begin() as conn:
                assert list((await conn.execute(text("SELECT id FROM parent"))).scalars()) == [1]
                await conn.execute(text("INSERT INTO parent DEFAULT VALUES"))
                assert await conn.scalar(text("SELECT max(id) FROM parent")) == 2
                assert await conn.scalar(text("PRAGMA foreign_keys")) == 1
                assert await conn.scalar(text("PRAGMA busy_timeout")) == 5000
                with pytest.raises(IntegrityError):
                    await conn.execute(text("INSERT INTO child VALUES (1, 999)"))
        finally:
            await state.engine.dispose()

    for _ in range(3):
        asyncio.run(exercise())
    assert len(builds) == 1


async def test_sqlite_templates_are_separate_for_each_metadata_tuple(harness):
    first, second = MetaData(), MetaData()
    Table("first", first, Column("id", Integer, primary_key=True))
    Table("second", second, Column("id", Integer, primary_key=True))
    builds = []

    def built(metadata, _conn, **_kwargs):
        builds.append(metadata)

    for metadata in (first, second):
        event.listen(metadata, "after_create", built)
    for metadatas, expected in [
        ((first,), {"first"}),
        ((second,), {"second"}),
        ((first, second), {"first", "second"}),
        ((first,), {"first"}),
    ]:
        state = await harness.make_db_state(*metadatas)
        try:
            async with state.engine.connect() as conn:
                names = await conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                )
                assert set(names.scalars()) == expected
        finally:
            await state.engine.dispose()
    assert builds == [first, second, first, second]


async def test_file_sqlite_still_creates_missing_tables_without_losing_rows(harness, tmp_path):
    metadata = MetaData()
    table = Table("kept", metadata, Column("id", Integer, primary_key=True))
    path = tmp_path / "existing.db"
    for expected in ([], [1]):
        state = await harness.make_db_state(metadata, file=path)
        try:
            async with state.engine.begin() as conn:
                assert list((await conn.execute(table.select())).scalars()) == expected
                if not expected:
                    await conn.execute(table.insert().values(id=1))
        finally:
            await state.engine.dispose()
