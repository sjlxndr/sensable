# SPDX-License-Identifier: Apache-2.0
"""The PostgreSQL reset between storage tests (docs/specs/storage-test-reset.md, Acceptance).

Runs only with SENSABLE_TEST_DATABASE_URL set: on SQLite every test already gets a new file.
"""

import asyncio
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, func, insert, select, table, text
from sqlalchemy.ext.asyncio import create_async_engine

from sensable.storage import migrate
from sensable.storage.migrate import alembic_config
from sensable.storage.tables import devices, messages, readings

from .conftest import _truncate_postgres, test_database_url

URL = test_database_url()
APP = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not URL, reason="the reset under test is PostgreSQL's")


def head() -> str:
    rev = ScriptDirectory.from_config(alembic_config()).get_current_head()
    assert rev
    return rev


def tables(conn: Connection) -> list[str]:
    return list(
        conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).all()
    )


def run(fn):
    async def go():
        eng = create_async_engine(URL)
        try:
            async with eng.begin() as conn:
                return await conn.run_sync(fn)
        finally:
            await eng.dispose()

    return asyncio.run(go())


def test_truncation_empties_every_table_and_keeps_the_revision() -> None:
    async def up() -> None:
        eng = create_async_engine(URL)
        await migrate.upgrade(eng)
        await eng.dispose()

    # Whatever the test before left, rows or an older revision, goes first.
    _truncate_postgres(URL)
    asyncio.run(up())
    old = datetime(2026, 1, 1, tzinfo=UTC)

    def write(conn: Connection) -> None:
        conn.execute(
            insert(devices).values(
                id="zigbee:0xa000000000000001",
                friendly_name="greenhouse_th",
                transport="zigbee2mqtt",
                properties=[],
                in_catalog=True,
                created_at=old,
            )
        )
        conn.execute(
            insert(readings),
            [
                {
                    "device_id": "zigbee:0xa000000000000001",
                    "property": "temperature",
                    "ts": ts,
                    "value": 1.0,
                }
                for ts in (old, old + timedelta(days=30))
            ],
        )
        conn.execute(
            insert(messages).values(device_id="zigbee:0xa000000000000001", ts=old, payload={})
        )
        if conn.scalar(text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")):
            conn.execute(
                text(
                    "SELECT compress_chunk(c, if_not_compressed => true)"
                    " FROM show_chunks('readings') c"
                )
            )
            assert conn.scalar(
                text(
                    "SELECT count(*) FROM timescaledb_information.chunks"
                    " WHERE hypertable_name = 'readings' AND is_compressed"
                )
            )

    run(write)
    _truncate_postgres(URL)

    def check(conn: Connection) -> None:
        for name in tables(conn):
            if name != "alembic_version":
                assert conn.scalar(select(func.count()).select_from(table(name))) == 0, name
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == head()
        new = conn.execute(
            insert(messages).values(device_id="x", ts=old, payload={}).returning(messages.c.id)
        )
        assert new.scalar_one() == 1
        conn.execute(messages.delete())

    run(check)


def test_the_fixture_truncates_honors_the_marker_and_migrates_up() -> None:
    sequence = ["tests/storage_reset_sequence.py"]
    # This repository's own pytest, on a file of this repository.
    r = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA", *sequence],
        cwd=APP,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )
    summary = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    assert re.search(r"\b4 passed\b", summary), r.stdout + r.stderr
    assert not re.search(r"skipped|failed|error", summary), r.stdout + r.stderr
