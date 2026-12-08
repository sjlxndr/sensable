# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.auth import AuthError, Identity
from sensable.config import Settings, SiteConfig

from .transports import TRANSPORTS

FIXTURES = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[2]


def bridge_devices() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "bridge_devices.json").read_text())


def site_config(
    kinds: list[Any] | None = None, types: list[Any] | None = None, **over: Any
) -> SiteConfig:
    """The test site's config, its panels and designations validated with ``kinds`` and
    ``types`` (discovery's when None)."""
    base: dict[str, Any] = {
        "site": {"name": "Test Site", "timezone": "America/Chicago"},
        "auth": {
            "users": [
                {"email": "admin@example.com", "roles": ["admin"]},
                {"email": "viewer@example.com", "roles": ["viewer"]},
                {"email": "op@example.com", "roles": ["operator"]},
            ]
        },
        "locations": [{"id": "greenhouse", "name": "Greenhouse"}, {"id": "porch", "name": "Porch"}],
        "devices": {
            "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
            "outdoor_th": {"location": "porch", "label": "Outdoor"},
            "greenhouse_plug": {"location": "greenhouse"},
        },
        "alerts": {
            "rules": [
                {
                    "name": "Greenhouse too cold",
                    "match": {"location": "greenhouse"},
                    "property": "temperature",
                    "below": 4,
                    "hysteresis": 1,
                    "for": "10m",
                    "repeat": "1h",
                }
            ]
        },
    }
    base.update(over)
    return SiteConfig.model_validate(base, context={"kinds": kinds, "types": types})


class HeaderVerifier:
    """Test double: identity from a plain header. Never used outside tests."""

    async def verify(self, request: Request) -> Identity:
        email = request.headers.get("X-Test-User")
        if not email:
            raise AuthError(401, "no identity")
        return Identity(email=email, subject=email)


def _postgres(url: str, reset: Literal["drop", "truncate"]) -> None:
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    async def go() -> None:
        eng = create_async_engine(url)
        async with eng.begin() as conn:
            # A running TimescaleDB policy job (e.g. compression) and the reset each wait on a
            # lock the other holds (issue #9). Stopping this database's scheduler ends its jobs;
            # the next CREATE EXTENSION restarts it.
            timescale = await conn.scalar(
                text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
            )
            if timescale:
                await conn.execute(text("SELECT _timescaledb_functions.stop_background_workers()"))
            if reset == "drop":
                await conn.execute(text("DROP SCHEMA public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
            else:
                names = (
                    await conn.scalars(
                        text(
                            "SELECT quote_ident(tablename) FROM pg_tables"
                            " WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
                        )
                    )
                ).all()
                if names:
                    await conn.execute(text(f"TRUNCATE {', '.join(names)} RESTART IDENTITY"))
        await eng.dispose()

    asyncio.run(go())


_worker_databases: dict[str, str] = {}


def test_database_url() -> str:
    """The PostgreSQL URL this process tests against, or "" for SQLite. Under pytest-xdist it
    names the worker's own database on ``SENSABLE_TEST_DATABASE_URL``'s server."""
    url = os.environ.get("SENSABLE_TEST_DATABASE_URL", "")
    return _worker_database(url) if url else ""


test_database_url.__test__ = False  # type: ignore[attr-defined]


def _worker_database(url: str) -> str:
    """Under pytest-xdist, this worker's own database beside ``url``'s, created if missing with
    the TimescaleDB extension when ``url``'s database has it, so workers never reset each
    other's tables. A pytest a test starts inherits the worker's name and shares its database."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not worker:
        return url
    if url in _worker_databases:
        return _worker_databases[url]
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine

    base = make_url(url)
    mine = base.set(database=f"{base.database}_{worker}")

    async def go() -> None:
        eng = create_async_engine(base, isolation_level="AUTOCOMMIT")
        async with eng.connect() as conn:
            timescale = await conn.scalar(
                text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
            )
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": mine.database}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{mine.database}"'))
        await eng.dispose()
        if timescale:
            eng = create_async_engine(mine, isolation_level="AUTOCOMMIT")
            async with eng.connect() as conn:
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
            await eng.dispose()

    asyncio.run(go())
    _worker_databases[url] = mine.render_as_string(hide_password=False)
    return _worker_databases[url]


def _reset_postgres(url: str) -> None:
    """Drop and recreate `public`, for a test that migrates for itself."""
    _postgres(url, "drop")


def _truncate_postgres(url: str) -> None:
    """Empty every table but `alembic_version`, leaving the schema at its revision."""
    _postgres(url, "truncate")


@pytest.fixture
def settings(tmp_path: Path, request: pytest.FixtureRequest) -> Settings:
    return make_settings(tmp_path, request, ["bench"])


def make_settings(
    tmp_path: Path, request: pytest.FixtureRequest, transports: list[str]
) -> Settings:
    """A test's settings, with ``transports`` enabled. The core's tests enable the throwaway
    ``bench`` transport, which every app they make must be given (``tests.transports``)."""
    # .github/local-suite also runs the storage tests against TimescaleDB (ADR-0004), where a
    # test marked empty_schema starts with no tables and every other test with the schema
    # standing and empty (docs/specs/storage-test-reset.md).
    url = test_database_url()
    if url:
        if request.node.get_closest_marker("empty_schema"):
            _reset_postgres(url)
        else:
            _truncate_postgres(url)
    else:
        url = f"sqlite+aiosqlite:///{tmp_path}/t.db"
    (tmp_path / "users").mkdir()  # setup creates it on the host
    return Settings(
        database_url=url,
        static_dir=None,
        public_url="https://sensable.test",
        metrics_enabled=True,
        users_dir=tmp_path / "users",
        transports=transports,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(
        settings,
        site_config(),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


def feed(client: TestClient, topic: str, payload: Any) -> None:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    client.portal.call(client.app.state.svc.transports.handle, topic, raw)  # type: ignore[union-attr,attr-defined]
