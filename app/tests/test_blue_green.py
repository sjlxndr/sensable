# SPDX-License-Identifier: Apache-2.0
"""Blue/green lifespan state machine: parked, active and demoted
(docs/specs/blue-green-standup.md, acceptance criteria 2 to 4)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from sensable import deploy
from sensable.api.app import create_app
from sensable.config import Settings

from .conftest import HeaderVerifier, make_settings, site_config
from .transports import TRANSPORTS

ADMIN = {"X-Test-User": "admin@example.com"}


def _settings(
    tmp_path: Path, request: pytest.FixtureRequest, color: str | None, f: Path
) -> Settings:
    s = make_settings(tmp_path, request, ["bench"])
    return s.model_copy(update={"color": color, "active_color_file": f})


def _app(settings: Settings) -> FastAPI:
    return create_app(
        settings, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )


def _count_migrations(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    import sensable.storage.migrate as mig

    calls = {"n": 0}
    real = mig.upgrade

    async def counting(engine: Any) -> None:
        calls["n"] += 1
        await real(engine)

    monkeypatch.setattr(mig, "upgrade", counting)
    return calls


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app), base_url="https://sensable.test", headers=ADMIN
    )


async def test_parked_refuses_traffic_and_never_migrates(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    migrations = _count_migrations(monkeypatch)
    f = tmp_path / "active_color"  # missing: nobody active
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "parked"
        assert app.state.svc is None
        assert migrations["n"] == 0  # a parked color opens no storage, so runs no migration
        async with _client(app) as c:
            assert (await c.get("/healthz")).status_code == 200
            readyz = await c.get("/readyz")
            assert readyz.status_code == 503
            assert readyz.json()["role"] == "parked"
            blocked = await c.get("/api/v1/devices")
            assert blocked.status_code == 503
            assert blocked.headers["Retry-After"] == "5"


async def test_promote_from_parked_builds_and_serves(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    migrations = _count_migrations(monkeypatch)
    f = tmp_path / "active_color"
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "parked"
        f.write_text("blue\n")
        await app.state.reconcile()
        assert app.state.role == "active"
        assert app.state.svc is not None
        assert migrations["n"] == 1  # built exactly once, on promotion
        async with _client(app) as c:
            assert (await c.get("/api/v1/devices")).status_code == 200
            assert (await c.get("/readyz")).json()["role"] == "active"


async def test_demote_keeps_reads_but_refuses_writes(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"
        f.write_text("green\n")  # the other color is active now
        await app.state.reconcile()
        assert app.state.role == "demoted"
        assert app.state.svc is not None  # still serving reads
        assert app.state.svc.tasks == []  # workers stopped, so no writers and no broker identity
        assert app.state.svc.transports.connected is False
        async with _client(app) as c:
            assert (await c.get("/api/v1/devices")).status_code == 200
            readyz = await c.get("/readyz")
            assert readyz.status_code == 200  # demoted readiness is the database alone
            assert readyz.json() == {
                "status": "ok",
                "role": "demoted",
                "checks": {"database": True},
            }
            write = await c.post("/api/v1/panels", json={})
            assert write.status_code == 503
            assert write.headers["Retry-After"] == "5"


async def test_promotion_rebuilds_services(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A re-promoted (rolled-back) color rebuilds from the database rather than reusing stale
    # in-memory state (acceptance criterion 4).
    migrations = _count_migrations(monkeypatch)
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        first = app.state.svc
        f.write_text("green\n")
        await app.state.reconcile()  # demote
        f.write_text("blue\n")
        await app.state.reconcile()  # re-promote
        assert app.state.role == "active"
        assert app.state.svc is not first  # a fresh Services, not the demoted one
        assert migrations["n"] == 2  # built on the first promotion and again on the rollback


def test_role_probe_reports_active(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import urllib.request

    from sensable.__main__ import main

    class Resp:
        status = 200

        def read(self) -> bytes:
            return b'{"role": "active", "status": "ok"}'

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Resp())
    assert main(["role"]) == 0
    assert capsys.readouterr().out.strip() == "role=active ready=1"


def test_role_probe_reports_parked_on_503(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io
    import urllib.error
    import urllib.request

    from sensable.__main__ import main

    def raise_503(*a: object, **k: object) -> object:
        raise urllib.error.HTTPError(
            "http://127.0.0.1:8000/readyz", 503, "", None, io.BytesIO(b'{"role": "parked"}')
        )

    monkeypatch.setattr(urllib.request, "urlopen", raise_503)
    assert main(["role"]) == 0
    assert capsys.readouterr().out.strip() == "role=parked ready=0"


def test_role_probe_reports_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import urllib.request

    from sensable.__main__ import main

    def boom(*a: object, **k: object) -> object:
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert main(["role"]) == 1
    assert capsys.readouterr().out.strip() == "role=unreachable ready=0"


async def test_blue_green_off_is_always_active(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    f = tmp_path / "active_color"  # never written
    app = _app(_settings(tmp_path, request, None, f))
    assert deploy.blue_green_enabled(None) is False
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"  # no color set: serves regardless of the file
        assert app.state.svc is not None
        async with _client(app) as c:
            assert (await c.get("/api/v1/devices")).status_code == 200


async def test_classify_the_four_cases(tmp_path: Path) -> None:
    # The read-only classifier backs both the migration step and standup's probe
    # (acceptance criterion 9). fresh -> behind -> at-head, plus a stamped future revision -> ahead.
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from sensable.storage import migrate

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/m.db")
    try:
        assert await migrate.classify(engine) == "fresh"  # nothing stamped
        await _upgrade_to(engine, "0001")
        assert await migrate.classify(engine) == "behind"  # a known revision short of head
        await migrate.upgrade(engine)
        assert await migrate.classify(engine) == "at-head"
        async with engine.begin() as conn:  # a revision this image's scripts cannot resolve
            await conn.execute(text("UPDATE alembic_version SET version_num = '9999_future'"))
        assert await migrate.classify(engine) == "ahead"
    finally:
        await engine.dispose()


async def test_upgrade_skips_when_at_head_or_ahead(tmp_path: Path) -> None:
    # skip-upgrade-when-ahead (acceptance criterion 9): an ahead database is left as-is and does not
    # raise, where Alembic's own upgrade-to-head would raise "Can't locate revision".
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from sensable.storage import migrate

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/m.db")
    try:
        assert await migrate.upgrade(engine) == "fresh"  # fresh upgrades to head
        assert await migrate.upgrade(engine) == "at-head"  # second run is a no-op
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE alembic_version SET version_num = '9999_future'"))
        assert await migrate.upgrade(engine) == "ahead"  # does not raise, leaves the schema as-is
        assert await migrate.classify(engine) == "ahead"  # still ahead: nothing was applied
    finally:
        await engine.dispose()


async def test_ddl_hook_makes_a_killed_migration_roll_back(tmp_path: Path) -> None:
    # The per-backend transactional-DDL hook (acceptance criterion 9): with it applied, DDL that is
    # aborted before commit rolls back; without it, SQLite's pysqlite autocommits the DDL and the
    # tables survive (the prove-red case the comment below exercises).
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from sensable.storage import migrate

    async def _tables(url: str) -> list[str]:
        eng = create_async_engine(url)
        try:
            async with eng.connect() as conn:
                return list(
                    (
                        await conn.execute(
                            text("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                        )
                    ).scalars()
                )
        finally:
            await eng.dispose()

    async def _run_then_abort(engine: object) -> None:
        with pytest.raises(RuntimeError):
            async with engine.begin() as conn:  # type: ignore[attr-defined]
                await conn.execute(text("CREATE TABLE a (id INTEGER PRIMARY KEY)"))
                await conn.execute(text("CREATE TABLE b (id INTEGER PRIMARY KEY)"))
                raise RuntimeError("killed mid-migration")

    hooked_url = f"sqlite+aiosqlite:///{tmp_path}/hooked.db"
    engine = create_async_engine(hooked_url)
    migrate.make_ddl_transactional(engine)
    await _run_then_abort(engine)
    await engine.dispose()
    assert await _tables(hooked_url) == []  # the hook rolled the DDL back

    # Prove red: the same abort without the hook leaves the tables behind (pysqlite autocommits DDL).
    bare_url = f"sqlite+aiosqlite:///{tmp_path}/bare.db"
    bare = create_async_engine(bare_url)
    await _run_then_abort(bare)
    await bare.dispose()
    assert await _tables(bare_url) == ["a", "b"]


async def test_bus_close_wakes_waiters_and_stops_publishing() -> None:
    # A demotion ends held SSE streams by closing the bus; the stream loop waits on wait_closed()
    # alongside its queue, so close() must wake it at once (acceptance criterion 4).
    from sensable.bus import Bus

    bus = Bus()
    assert bus.closed is False
    waiter = asyncio.ensure_future(bus.wait_closed())
    await asyncio.sleep(0)
    assert not waiter.done()  # nothing has closed it yet
    bus.close()
    await asyncio.wait_for(waiter, timeout=1)  # wakes immediately, not on any timeout
    assert bus.closed is True
    async with bus.subscribe() as q:  # publish is a no-op once closed, so no new events queue
        bus.publish("x", {"a": 1})
        assert q.empty()


async def test_events_stream_ends_promptly_on_bus_close(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    # The real /api/v1/events handler must end its stream when the bus closes, within the drain
    # rather than on its 15s keepalive (acceptance criterion 4). Driven at the raw ASGI level: the
    # httpx client buffers SSE and cannot observe an incremental end. Prove-red: the pre-wake loop
    # blocked on q.get() and never ended on close, so the task below never completed.
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"
        bus = app.state.svc.bus
        sent: list[dict[str, Any]] = []
        connected = asyncio.Event()

        async def receive() -> dict[str, Any]:
            connected.set()
            await bus.wait_closed()  # stay "connected" until the demotion; never disconnect first
            await asyncio.sleep(3600)
            return {"type": "http.disconnect"}

        async def send(msg: dict[str, Any]) -> None:
            sent.append(msg)

        scope = {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "path": "/api/v1/events",
            "raw_path": b"/api/v1/events",
            "query_string": b"",
            "root_path": "",
            "scheme": "https",
            "headers": [(b"host", b"sensable.test"), (b"x-test-user", b"admin@example.com")],
            "server": ("sensable.test", 443),
            "client": ("127.0.0.1", 1234),
        }
        task = asyncio.ensure_future(app(scope, receive, send))  # type: ignore[arg-type]
        await asyncio.wait_for(connected.wait(), timeout=2)
        await asyncio.sleep(0.05)  # let the stream reach its wait on the bus
        bus.close()  # what a demotion does
        await asyncio.wait_for(task, timeout=3)  # the handler returns well under the 15s keepalive
        assert any(m.get("type") == "http.response.start" for m in sent)


async def _upgrade_to(engine: object, revision: str) -> None:
    """Upgrade to a specific revision, so a test can put a database in the `behind` state."""
    from alembic import command

    from sensable.storage.migrate import alembic_config

    def _run(conn: object) -> None:
        cfg = alembic_config()
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)

    async with engine.begin() as conn:  # type: ignore[attr-defined]
        await conn.run_sync(_run)
