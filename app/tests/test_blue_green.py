# SPDX-License-Identifier: Apache-2.0
"""Blue/green lifespan state machine: parked, active and demoted
(docs/specs/blue-green-standup.md, acceptance criteria 2 to 4)."""

from __future__ import annotations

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
