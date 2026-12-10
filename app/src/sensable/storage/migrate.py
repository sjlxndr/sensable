# SPDX-License-Identifier: Apache-2.0
"""Run Alembic migrations programmatically at startup, and classify a database against this
image's scripts for skip-upgrade-when-ahead (docs/specs/blue-green-standup.md)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import Connection, event
from sqlalchemy.ext.asyncio import AsyncEngine

MIGRATIONS = Path(__file__).parent / "migrations"

MigrationState = Literal["fresh", "behind", "at-head", "ahead"]


def alembic_config(url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    if url:
        cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _upgrade(conn: Connection) -> None:
    cfg = alembic_config()
    cfg.attributes["connection"] = conn
    command.upgrade(cfg, "head")


def script_head() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def _current(conn: Connection) -> str | None:
    return MigrationContext.configure(conn).get_current_revision()


def _classify(conn: Connection, head: str | None) -> MigrationState:
    current = _current(conn)
    if current is None:
        return "fresh"
    if current == head:
        return "at-head"
    try:
        ScriptDirectory.from_config(alembic_config()).get_revision(current)
    except CommandError:
        # A revision this image's scripts cannot resolve: a newer image migrated the database.
        return "ahead"
    return "behind"


async def classify(engine: AsyncEngine) -> MigrationState:
    """Where the database stands against this image's migration scripts, read-only: it runs no
    migration, so a parked color's probe can report what a cutover would apply. ``fresh`` (nothing
    stamped) and ``behind`` (a known revision short of head) upgrade; ``at-head`` is a no-op;
    ``ahead`` (a revision the scripts cannot resolve, so a newer image ran it) is left as-is
    (skip-upgrade-when-ahead)."""
    head = script_head()
    async with engine.connect() as conn:
        return await conn.run_sync(_classify, head)


def make_ddl_transactional(engine: AsyncEngine) -> None:
    """Per-backend hook that makes a migration's DDL roll back on a kill, so an aborted cutover
    cannot leave a half-applied schema. SQLite's pysqlite driver autocommits each DDL statement
    unless its isolation emulation is turned off and ``BEGIN`` is issued explicitly; PostgreSQL and
    TimescaleDB have transactional DDL already and need nothing. A new backend adds its case here,
    so no crash-safety logic is scattered across the migration path. Apply it only to the dedicated
    migration engine (``Storage.open``), so the runtime engine keeps its normal transaction
    behavior."""
    if engine.dialect.name != "sqlite":
        return
    sync = engine.sync_engine

    @event.listens_for(sync, "connect")
    def _no_autocommit(dbapi_conn: Any, _rec: Any) -> None:
        dbapi_conn.isolation_level = None  # stop pysqlite issuing its own BEGIN/COMMIT around DML

    @event.listens_for(sync, "begin")
    def _begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")  # one real transaction wraps the DDL, so a kill rolls it back


async def upgrade(engine: AsyncEngine) -> MigrationState:
    """Upgrade to head when the database is behind, skipping when at head or ahead
    (skip-upgrade-when-ahead). Returns the classification. The DDL rolls back on a kill when
    ``make_ddl_transactional`` has been applied to ``engine`` first (``Storage.open`` does so on a
    dedicated migration engine)."""
    state = await classify(engine)
    if state in ("at-head", "ahead"):
        return state
    async with engine.begin() as conn:
        await conn.run_sync(_upgrade)
    return state
