# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from zbui.api.app import create_app
from zbui.auth import AuthError, Identity
from zbui.config import Settings, SiteConfig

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


def _reset_postgres(url: str) -> None:
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    async def go() -> None:
        eng = create_async_engine(url)
        async with eng.begin() as conn:
            # A running TimescaleDB policy job (e.g. compression) and the DROP
            # each wait on a lock the other holds. Stopping this database's
            # scheduler ends its jobs; the next CREATE EXTENSION restarts it.
            timescale = await conn.scalar(
                text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
            )
            if timescale:
                await conn.execute(text("SELECT _timescaledb_functions.stop_background_workers()"))
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await eng.dispose()

    asyncio.run(go())


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # .github/local-suite also runs the storage-heavy tests against PostgreSQL/TimescaleDB
    # (ADR-0004).
    url = os.environ.get("ZBUI_TEST_DATABASE_URL")
    if url:
        _reset_postgres(url)
    else:
        url = f"sqlite+aiosqlite:///{tmp_path}/t.db"
    return Settings(
        database_url=url,
        static_dir=None,
        public_url="https://zbui.test",
        metrics_enabled=True,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://zbui.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


def feed(client: TestClient, topic: str, payload: Any) -> None:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    client.portal.call(client.app.state.svc.ingest.handle, topic, raw)  # type: ignore[union-attr,attr-defined]
