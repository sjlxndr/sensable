# SPDX-License-Identifier: Apache-2.0
"""Zigbee2MQTT's own tests run the app with the real transport enabled, fed its topics."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings
from tests.conftest import HeaderVerifier, make_settings, site_config

FIXTURES = Path(__file__).parent / "fixtures"


def bridge_devices() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "bridge_devices.json").read_text())


@pytest.fixture
def settings(tmp_path: Path, request: pytest.FixtureRequest) -> Settings:
    return make_settings(tmp_path, request, ["zigbee2mqtt"])


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


def feed(client: TestClient, topic: str, payload: Any) -> None:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    client.portal.call(client.app.state.svc.transports.handle, topic, raw)  # type: ignore[union-attr,attr-defined]
