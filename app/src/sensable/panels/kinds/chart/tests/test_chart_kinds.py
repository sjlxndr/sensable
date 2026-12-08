# SPDX-License-Identifier: Apache-2.0
"""The chart beside other kinds and types (docs/specs/kind-add-ons.md, criteria 6 and 16): it
shades any installed designation through its ``name`` and ``periods`` alone, and its schemas sit
in the generated documents beside another kind's."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig, site_config_schema
from sensable.panels.kinds.chart import KIND as CHART
from tests.conftest import HeaderVerifier, site_config
from tests.kinds import PROBE, PROBE_TYPE
from tests.transports import ID, TRANSPORTS, devices

TH = ID["greenhouse_th"]  # greenhouse_th
PLUG = ID["greenhouse_plug"]  # greenhouse_plug
NOW = datetime(2026, 3, 2, 22, tzinfo=UTC)
MARK = {"kind": "probe_type", "name": "Mark", "property": "power"}
TEMPS: dict[str, Any] = {
    "kind": "chart",
    "id": "temps",
    "location": "greenhouse",
    "title": "Temperatures",
    "settings": {
        "lines": [{"device": "greenhouse_th", "property": "temperature"}],
        "shade": ["greenhouse_plug"],
    },
}
PROBED: dict[str, Any] = {
    "kind": "probe",
    "id": "probed",
    "location": "porch",
    "title": "Probed",
    "settings": {"lines": [{"device": "outdoor_th", "property": "temperature"}]},
}
KINDS = [CHART, PROBE]


def config(types: list[Any]) -> SiteConfig:
    plug: dict[str, Any] = {"location": "greenhouse"}
    if types:
        plug["designation"] = MARK
    return site_config(
        kinds=KINDS,
        types=types,
        devices={"greenhouse_plug": plug},
        panels=[TEMPS, PROBED],
    )


@contextmanager
def stack(settings: Settings, types: list[Any]) -> Iterator[TestClient]:
    app = create_app(
        settings,
        config(types),
        kinds=KINDS,
        types=types,
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        devices(c)
        yield c


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("sensable.panels.kind.utcnow", lambda: NOW)
    yield


def iso(ts: datetime) -> str:
    return ts.isoformat().replace("+00:00", "Z")


def test_a_chart_shades_another_types_designation(settings: Settings, now: None) -> None:
    start = NOW - timedelta(hours=2)
    with stack(settings, [PROBE_TYPE]) as c:
        r = c.get("/api/v1/panels/temps/chart", params={"from": iso(start), "to": iso(NOW)})
        assert r.status_code == 200, r.text
        assert r.json()["shade"] == [
            {
                "device_id": PLUG,
                "name": "Mark",
                "intervals": [{"start": iso(start), "end": iso(NOW), "ongoing": True}],
            }
        ]


def test_the_chart_route_refuses_another_kinds_panel(settings: Settings) -> None:
    with stack(settings, [PROBE_TYPE]) as c:
        r = c.get("/api/v1/panels/probed/chart")
        assert r.status_code == 404 and r.json()["detail"] == "panel not found"


def test_a_shade_entry_of_a_type_not_installed_is_unavailable(settings: Settings) -> None:
    with stack(settings, [PROBE_TYPE]) as c:
        r = c.post("/api/v1/device-settings/import", headers={"X-Requested-With": "sensable"})
        assert r.status_code == 200, r.text
    with stack(settings, []) as c:
        (temps,) = [p for p in c.get("/api/v1/panels").json() if p["id"] == "temps"]
        assert temps["settings"]["shade"] == [{"device": PLUG, "name": None, "available": False}]


# ---------------------------------------------------------------- generated schemas (criterion 16)
def test_the_config_schema_holds_the_chart_beside_another_kind() -> None:
    v = Draft202012Validator(site_config_schema(KINDS, [PROBE_TYPE]))
    assert v.is_valid({"panels": [TEMPS, PROBED]})
    assert not v.is_valid({"panels": [{**TEMPS, "settings": {"lines": [{"device": "x"}]}}]})
    assert not v.is_valid({"panels": [{**TEMPS, "settings": {"x": 1}}]})
    # probe's fields are a subset of the chart's, so the variant shows the other way round
    labeled = {"lines": [{"device": "outdoor_th", "property": "temperature", "label": "Out"}]}
    assert v.is_valid({"panels": [{**TEMPS, "settings": labeled}]})
    assert not v.is_valid({"panels": [{**PROBED, "settings": labeled}]})


def test_listed_chart_panels_match_the_openapi_panel_out(settings: Settings) -> None:
    with stack(settings, [PROBE_TYPE]) as c:
        r = c.post("/api/v1/device-settings/import", headers={"X-Requested-With": "sensable"})
        assert r.status_code == 200, r.text
        r = c.patch(
            f"/api/v1/devices/{TH}/settings",
            json={"hidden": True},
            headers={"X-Requested-With": "sensable"},
        )
        assert r.status_code == 200
        doc = c.app.openapi()  # type: ignore[attr-defined]
        listed = c.get("/api/v1/panels", headers={"X-Test-User": "viewer@example.com"}).json()
        v = Draft202012Validator(
            {"$ref": "#/components/schemas/PanelOut", "components": doc["components"]}
        )
        (temps,) = [p for p in listed if p["id"] == "temps"]
        assert (temps["available"], temps["settings"]) == (False, None)
        for p in listed:
            assert v.is_valid(p), p
        admin = c.get("/api/v1/panels").json()
        for p in admin:
            assert v.is_valid(p), p
        assert not v.is_valid({**admin[0], "kind": "gone"})
        gone = {**admin[0], "kind": "gone", "installed": False, "settings": None}
        assert v.is_valid(gone)
