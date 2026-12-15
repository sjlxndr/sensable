# SPDX-License-Identifier: Apache-2.0
"""Four tests that only mean something in this order, so a bare `pytest` does not collect them:
`test_storage_reset.py` runs this file as a session of its own, which keeps the file's order
(docs/specs/storage-test-reset.md, Acceptance). Each step depends on what the one before left in
the database at `test_database_url()`.
"""

import asyncio

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import Connection, func, select, table, text
from sqlalchemy.ext.asyncio import create_async_engine

from sensable.config import Settings
from sensable.storage.migrate import alembic_config

from .conftest import test_database_url
from .transports import ID, report

URL = test_database_url()
pytestmark = pytest.mark.skipif(not URL, reason="runs only against PostgreSQL")


def run(fn):
    async def go():
        eng = create_async_engine(URL)
        try:
            async with eng.begin() as conn:
                return await conn.run_sync(fn)
        finally:
            await eng.dispose()

    return asyncio.run(go())


def tables(conn: Connection) -> list[str]:
    return list(
        conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).all()
    )


def revision(conn: Connection) -> str | None:
    return conn.scalar(text("SELECT version_num FROM alembic_version"))


def head() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def test_1_writes_a_message_through_the_app(client: TestClient) -> None:
    report(client, ID["greenhouse_th"], {"temperature": 21.5}, name="greenhouse_th")
    assert run(lambda c: c.scalar(text("SELECT count(*) FROM messages")))


def test_2_finds_the_schema_standing_and_empty(settings: Settings) -> None:
    def check(conn: Connection) -> None:
        assert "messages" in tables(conn)
        assert revision(conn) == head()
        assert conn.scalar(text("SELECT count(*) FROM messages")) == 0

    run(check)


@pytest.mark.empty_schema
def test_3_starts_from_an_empty_schema_and_stops_at_0004(settings: Settings) -> None:
    assert run(tables) == []

    def down(conn: Connection) -> None:
        cfg = alembic_config()
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0004")

    run(down)
    assert run(revision) == "0004"


def test_4_starts_the_app_from_0004(client: TestClient) -> None:
    def check(conn: Connection) -> None:
        assert revision(conn) == head()
        names = tables(conn)
        assert "panels" in names
        for name in names:
            if name != "alembic_version":
                rows = select(func.count()).select_from(table(name))
                if name == "kv":
                    # The automation engine stores the schedule basis at startup.
                    rows = rows.where(text("key != 'schedule.basis'"))
                assert conn.scalar(rows) == 0, name

    run(check)
