# SPDX-License-Identifier: Apache-2.0
"""The generic transport's own tests run the app with it enabled, fed its topics."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings
from tests.conftest import HeaderVerifier, make_settings, site_config
from tests.transports import FakeClient

BASE = "sensable"
H = {"X-Requested-With": "sensable"}
ADMIN = {**H, "X-Test-User": "admin@example.com"}
OP = {**H, "X-Test-User": "op@example.com"}


@pytest.fixture
def settings(tmp_path: Path, request: pytest.FixtureRequest) -> Settings:
    return make_settings(tmp_path, request, ["generic"])


@contextmanager
def started(settings: Settings) -> Iterator[TestClient]:
    app = create_app(
        settings,
        site_config(features={"control": True}),
        verifier=HeaderVerifier(),
        background=False,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with started(settings) as c:
        yield c


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def raw(payload: Any) -> bytes:
    return payload if isinstance(payload, bytes) else json.dumps(payload).encode()


def feed(
    c: TestClient,
    topic: str,
    payload: Any,
    *,
    retained: bool = False,
    at: datetime | None = None,
) -> None:
    """Hand one message to the connection subscribed to its topic, as the broker would."""
    c.portal.call(partial(svc(c).transports.handle, topic, raw(payload), at, retained=retained))


def deliver(c: TestClient, topic: str, payload: Any) -> None:
    """Hand one message straight to the generic connection, subscribed to its topic or not."""
    c.portal.call(svc(c).transports.connection("generic").handle, topic, raw(payload))


def state(c: TestClient, seg: str, values: Any, *, retained: bool = False) -> None:
    feed(c, f"{BASE}/{seg}/state", values, retained=retained)


def meta(c: TestClient, seg: str, body: Any) -> None:
    feed(c, f"{BASE}/{seg}/meta", body, retained=True)


def device(c: TestClient, device_id: str) -> dict[str, Any]:
    r = c.get(f"/api/v1/devices/{device_id}")
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def props(c: TestClient, device_id: str) -> dict[str, dict[str, Any]]:
    return {p["property"]: p for p in device(c, device_id)["properties"]}


def mqtt(c: TestClient) -> FakeClient:
    client = FakeClient()
    svc(c).transports.connection("generic").client = client
    return client
