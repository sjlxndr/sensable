# SPDX-License-Identifier: Apache-2.0
"""Blue/green lifespan state machine: the settled parked and active roles, the transitional
starting and stopping phases, and the brief-pause cutover's handoff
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
from sensable.storage.repo import Storage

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

    async def counting(engine: Any) -> Any:
        calls["n"] += 1
        return await real(engine)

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


async def test_demote_parks_and_refuses_all_traffic(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    # Brief-pause (acceptance criterion 4): a demotion fully stands the color down. It ends held SSE
    # streams through the bus, stops the workers, releases MQTT and closes storage, then parks, so
    # the database has no second writer and no second reader either. Reads 503 like everything else.
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"
        was = app.state.svc
        f.write_text("green\n")  # the other color is active now
        await app.state.reconcile()
        assert app.state.role == "parked"
        assert app.state.svc is None
        assert was.bus.closed is True  # held SSE streams were ended, not waited on
        assert was.tasks == []  # workers stopped, so MQTT identity released
        async with _client(app) as c:
            readyz = await c.get("/readyz")
            assert readyz.status_code == 503
            assert readyz.json() == {"status": "parked", "role": "parked", "echo": "green"}
            read = await c.get("/api/v1/devices")
            assert read.status_code == 503  # a parked color serves no reads either
            assert read.headers["Retry-After"] == "5"
            write = await c.post("/api/v1/panels", json={})
            assert write.status_code == 503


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
        assert app.state.svc is not first  # a fresh Services, not the stood-down one
        assert migrations["n"] == 2  # built on the first promotion and again on the rollback


async def test_promotion_cancel_check_skips_build_when_color_moves_on(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Phase-2 cancel check (acceptance criterion 3): a promotion opens storage and migrates, then
    # re-reads active_color; if the cutover has moved on, it closes storage and stays parked having
    # run no build step, writer or broker identity. Here Storage.open flips the file as its side
    # effect, standing in for the cutover writing a different color while this color migrated.
    import sensable.api.app as app_mod

    migrations = _count_migrations(monkeypatch)
    built = {"n": 0}
    real_build = app_mod.build_services

    async def spy_build(*a: Any, **k: Any) -> Any:
        built["n"] += 1
        return await real_build(*a, **k)

    monkeypatch.setattr(app_mod, "build_services", spy_build)

    f = tmp_path / "active_color"
    f.write_text("blue\n")
    real_open = app_mod.Storage.open

    async def flipping_open(url: str) -> Any:
        store = await real_open(url)
        f.write_text("green\n")  # the cutover moved on while we migrated
        return store

    monkeypatch.setattr(app_mod.Storage, "open", staticmethod(flipping_open))

    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "parked"  # stood down at the cancel check
        assert app.state.svc is None
        assert migrations["n"] == 1  # storage was opened and migrated in phase 1
        assert built["n"] == 0  # but no service was built and no writer ran: phase 3 was skipped


async def test_readyz_reports_phases_and_demote_drains_before_closing(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    # readyz reports the transitional phases (acceptance criteria 2 and 5), and a demotion lets an
    # in-flight request finish against open storage before it closes it (criterion 4). A gate inside
    # Storage.open holds the promotion in `starting`; a counted in-flight request holds the
    # demotion in `stopping` with storage still open.
    import sensable.api.app as app_mod

    gate = asyncio.Event()
    real_open = app_mod.Storage.open

    async def gated_open(url: str) -> Any:
        await gate.wait()
        return await real_open(url)

    monkeypatch.setattr(app_mod.Storage, "open", staticmethod(gated_open))

    f = tmp_path / "active_color"  # missing: parked, so the lifespan's initial reconcile is a no-op
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "parked"
        # starting: a promotion blocked in Storage.open reports `starting`, not `parked` or `active`.
        f.write_text("blue\n")
        promote = asyncio.ensure_future(app.state.reconcile())
        await asyncio.sleep(0.05)
        assert app.state.role == "starting"
        async with _client(app) as c:
            r = await c.get("/readyz")
            assert r.status_code == 503 and r.json()["role"] == "starting"
        gate.set()
        await asyncio.wait_for(promote, timeout=3)
        assert app.state.role == "active"
        was = app.state.svc

        # stopping: a demotion with a counted request in flight reports `stopping`, and storage
        # stays open until that request leaves.
        app.state.inflight.enter()  # stand in for a request already past the role check
        f.write_text("green\n")
        demote = asyncio.ensure_future(app.state.reconcile())
        await asyncio.sleep(0.05)
        assert app.state.role == "stopping"
        assert await was.storage.ping() is True  # the drain is waiting on the in-flight request
        async with _client(app) as c:
            r = await c.get("/readyz")
            assert r.status_code == 503 and r.json()["role"] == "stopping"
        app.state.inflight.leave()  # the request finishes
        await asyncio.wait_for(demote, timeout=3)
        assert app.state.role == "parked"
        assert app.state.svc is None


async def test_demote_holds_in_stopping_when_in_flight_will_not_drain(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    # Single-writer protection (acceptance criteria 4 and 5): if an in-flight request does not finish
    # within the drain grace, the demotion must not report parked (which would let the cutover
    # promote the target and create two writers). It holds in stopping with storage still open,
    # leaving the cutover's quiesce timeout to hard-stop the container.
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    settings = _settings(tmp_path, request, "blue", f).model_copy(
        update={"drain_grace_seconds": 0.1}
    )
    app = _app(settings)
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"
        was = app.state.svc
        app.state.inflight.enter()  # a request that does not leave within the grace
        f.write_text("green\n")
        await app.state.reconcile()
        assert app.state.role == "stopping"  # not parked: it never claims a clean stand-down
        assert app.state.svc is None
        assert app.state.draining is was  # retained for teardown, not orphaned
        assert was.tasks == []  # workers stopped regardless of the drain, so MQTT is released
        assert await was.storage.ping() is True  # storage stays open, not torn out from under it
        app.state.inflight.leave()  # let the lifespan shut down cleanly


async def test_stuck_stopping_color_is_not_re_promoted_over_a_live_writer(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    # Single-writer protection (acceptance criterion 4): while a demotion is held in stopping with a
    # request still live against open storage, the watcher must not promote the same color back to
    # active, which would open a second storage and run a second set of writers in one container.
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    settings = _settings(tmp_path, request, "blue", f).model_copy(
        update={"drain_grace_seconds": 0.1}
    )
    app = _app(settings)
    async with app.router.lifespan_context(app):
        was = app.state.svc
        app.state.inflight.enter()  # a request that does not drain
        f.write_text("green\n")
        await app.state.reconcile()
        assert app.state.role == "stopping"
        assert app.state.draining is was
        f.write_text("blue\n")  # the cutover (or an abort) names this color active again
        await app.state.reconcile()
        assert app.state.role == "stopping"  # refused: still holding the teardown, not re-promoted
        assert app.state.svc is None  # no new Services built over the live writer
        app.state.inflight.leave()


async def test_active_runs_workers_and_demote_stops_them(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    # Criteria 3 and 4 with background=True: an active color actually runs the background writers, and
    # a demotion stops them (releasing the MQTT identity) before it parks. The other tests run with
    # background=False, where the workers never start, so their `tasks == []` is vacuous; this proves
    # the stop against running workers. Deleting _stop_tasks leaves tasks non-empty and fails here.
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    app = create_app(
        _settings(tmp_path, request, "blue", f),
        site_config(),
        verifier=HeaderVerifier(),
        background=True,
        transports=TRANSPORTS,
    )
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"
        s = app.state.svc
        assert s is not None and s.tasks  # the workers are running
        f.write_text("green\n")
        await app.state.reconcile()  # demote
        assert app.state.role == "parked"
        assert s.tasks == []  # _stop_tasks ran: workers cancelled, MQTT identity released


async def test_promotion_resets_role_on_a_failed_migration(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Promotion phase 1 opens storage and migrates; a failure there (a broken migration) must reset
    # the role to parked and re-raise, not leave it stuck at starting with nothing open. Removing the
    # try/except around Storage.open in _promote leaves the role at "starting" and fails this.
    f = tmp_path / "active_color"
    f.write_text("green\n")  # this color (blue) starts parked
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "parked"

        async def boom(*a: Any, **k: Any) -> Any:
            raise RuntimeError("broken migration")

        monkeypatch.setattr(Storage, "open", boom)
        f.write_text("blue\n")  # blue should now promote, but the migration fails
        with pytest.raises(RuntimeError, match="broken migration"):
            await app.state.reconcile()
        assert app.state.role == "parked"  # reset, not stuck at "starting"


async def test_demote_keeps_svc_and_storage_until_the_drain_finishes(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    # Criterion 4: a request already past the role check completes against open storage. svc stays set
    # and storage open across the drain, clearing only after teardown. Moving app.state.svc = None to
    # the top of _demote fails this: the reads inside release_soon see None / a closed database.
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"
        s = app.state.svc
        assert s is not None
        app.state.inflight.enter()  # a request in a handler, not yet left
        seen: dict[str, Any] = {}

        async def release_soon() -> None:
            await asyncio.sleep(0.05)  # let _demote reach the drain
            seen["svc"] = app.state.svc
            seen["ping"] = await s.storage.ping()
            app.state.inflight.leave()  # let the drain finish

        task = asyncio.create_task(release_soon())
        f.write_text("green\n")
        await app.state.reconcile()  # demote; the drain blocks until release_soon leaves
        await task
        assert seen["svc"] is s  # svc stayed set across the drain
        assert seen["ping"] is True  # storage stayed open across the drain
        assert app.state.role == "parked"
        assert app.state.svc is None  # cleared only after teardown


async def test_transient_read_error_leaves_the_role_unchanged(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A transient read error (an OSError other than "not found") on active_color leaves the role
    # unchanged rather than demoting on a flaky read (docs/specs/blue-green-standup.md). Deleting the
    # `except OSError: return None` branch lets the error propagate and fails this.
    f = tmp_path / "active_color"
    f.write_text("blue\n")
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.role == "active"
        orig = Path.read_text

        def boom(self: Path, *a: Any, **k: Any) -> str:
            if self == f:
                raise OSError("transient read error")
            return orig(self, *a, **k)

        monkeypatch.setattr(Path, "read_text", boom)
        await app.state.reconcile()
        assert app.state.role == "active"  # unchanged, not demoted on a flaky read


async def test_readyz_echoes_the_observed_active_color(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    # readyz echoes the active_color value the watcher last observed (docs/specs/
    # blue-green-standup.md), updated on every reconcile including no-ops, so the cutover can wait
    # for a settled report it knows this container has already acted on.
    f = tmp_path / "active_color"  # missing: neutral
    app = _app(_settings(tmp_path, request, "blue", f))
    async with app.router.lifespan_context(app):
        assert app.state.echo == "none"
        async with _client(app) as c:
            assert (await c.get("/readyz")).json()["echo"] == "none"
        f.write_text("green\n")  # names the other color: this one stays parked
        await app.state.reconcile()
        assert app.state.role == "parked"
        # echo tracked the file even though the role did not change
        assert app.state.echo == "green"
        f.write_text("blue\n")
        await app.state.reconcile()
        assert app.state.role == "active"
        assert app.state.echo == "blue"
        async with _client(app) as c:
            assert (await c.get("/readyz")).json()["echo"] == "blue"


def test_role_probe_reports_active(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import urllib.request

    from sensable.__main__ import main

    class Resp:
        status = 200

        def read(self) -> bytes:
            return b'{"role": "active", "status": "ok", "echo": "blue"}'

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Resp())
    assert main(["role"]) == 0
    assert capsys.readouterr().out.strip() == "role=active ready=1 echo=blue"


def test_role_probe_reports_parked_on_503(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io
    import urllib.error
    import urllib.request

    from sensable.__main__ import main

    def raise_503(*a: object, **k: object) -> object:
        raise urllib.error.HTTPError(
            "http://127.0.0.1:8000/readyz",
            503,
            "",
            None,
            io.BytesIO(b'{"role": "parked", "echo": "none"}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", raise_503)
    assert main(["role"]) == 0
    assert capsys.readouterr().out.strip() == "role=parked ready=0 echo=none"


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
