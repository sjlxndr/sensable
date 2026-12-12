# SPDX-License-Identifier: Apache-2.0
"""Storage.open waits for a database that is not reachable yet, and fails at once on any other
error (#259).

The errors are the ones a real PostgreSQL gives: a refused or reset connection while it starts
(OSError), and SQLSTATE 57P03 while it recovers; a wrong password is 28P01. A host that accepts
the connection and never answers is cut off by CONNECT_TIMEOUT."""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from asyncpg.exceptions import CannotConnectNowError, InvalidPasswordError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from sensable.storage import repo
from sensable.storage.repo import Storage

PASSWORD = "s3cret-not-logged"


@pytest.fixture(autouse=True)
def quick_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repo, "CONNECT_DELAYS", (0, 0, 0))


@pytest.fixture
def closed_port() -> Iterator[int]:
    """A port bound for the whole test and never listened on, so every connection is refused."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        yield s.getsockname()[1]


def _fail_first(monkeypatch: pytest.MonkeyPatch, *errors: BaseException) -> list[BaseException]:
    """Make the next connections raise ``errors`` in order, then connect for real."""
    pending = list(errors)
    real = AsyncEngine.connect

    def connect(self: AsyncEngine) -> Any:
        if pending:
            raise pending.pop(0)
        return real(self)

    monkeypatch.setattr(AsyncEngine, "connect", connect)
    return pending


def _starting_up() -> OperationalError:
    return OperationalError(
        "connect",
        None,
        CannotConnectNowError("the database system is not yet accepting connections"),
    )


def _retries(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage().startswith("database not reachable yet")]


async def test_waits_through_a_starting_database_then_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=repo.log.name)
    pending = _fail_first(
        monkeypatch, ConnectionRefusedError(), ConnectionResetError(), _starting_up()
    )
    store = await Storage.open(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    try:
        assert store.dialect == "sqlite"
        assert pending == []
        assert [r.attempt for r in _retries(caplog)] == [1, 2, 3]  # type: ignore[attr-defined]
    finally:
        await store.close()


async def test_gives_up_on_a_database_that_never_answers(
    caplog: pytest.LogCaptureFixture, closed_port: int
) -> None:
    caplog.set_level(logging.INFO, logger=repo.log.name)
    url = f"postgresql+asyncpg://sensable:{PASSWORD}@127.0.0.1:{closed_port}/sensable"
    with pytest.raises(ConnectionRefusedError):
        await Storage.open(url)
    assert len(_retries(caplog)) == len(repo.CONNECT_DELAYS)
    gave_up = [r for r in caplog.records if r.getMessage().startswith("database unreachable")]
    assert len(gave_up) == 1
    assert gave_up[0].levelno == logging.ERROR
    assert gave_up[0].attempts == len(repo.CONNECT_DELAYS) + 1  # type: ignore[attr-defined]
    logged = [r.getMessage() + repr(r.__dict__) for r in caplog.records]
    assert not any(PASSWORD in line for line in logged)


async def test_a_wrong_password_fails_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=repo.log.name)
    refused = OperationalError(
        "connect", None, InvalidPasswordError("password authentication failed")
    )
    pending = _fail_first(monkeypatch, refused, refused)
    with pytest.raises(OperationalError) as exc:
        await Storage.open(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    assert exc.value is refused
    assert len(pending) == 1  # one attempt, not retried
    assert _retries(caplog) == []


async def test_an_unopenable_sqlite_file_fails_at_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=repo.log.name)
    with pytest.raises(OperationalError):
        await Storage.open(f"sqlite+aiosqlite:///{tmp_path / 'missing' / 'db.sqlite'}")
    assert _retries(caplog) == []


async def test_an_attempt_that_never_answers_is_cut_off_and_retried(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=repo.log.name)
    monkeypatch.setattr(repo, "CONNECT_TIMEOUT", 0.2)

    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()  # accept the connection and never answer
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            await Storage.open(f"postgresql+asyncpg://sensable:x@127.0.0.1:{port}/sensable")
        assert time.monotonic() - started < 5
    finally:
        server.close()
    assert len(_retries(caplog)) == len(repo.CONNECT_DELAYS)
