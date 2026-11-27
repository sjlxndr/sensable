# SPDX-License-Identifier: Apache-2.0
"""On/off cycle tracking (docs/specs/heater-cycles.md)."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from zbui.config import Settings

from .conftest import REPO, HeaderVerifier, bridge_devices, site_config

T0 = datetime(2026, 3, 2, 12, tzinfo=UTC)
NOW = T0 + timedelta(hours=10)
PLUG = "greenhouse_plug"
CYCLES = {
    "property": "power",
    "above": 50,
    "compare": {"device": "outdoor_th", "property": "temperature"},
}


def devices(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        PLUG: {"location": "greenhouse", "cycles": CYCLES},
    }
    base.update(over)
    return base


def make_client(settings: Settings, **cfg: Any) -> TestClient:
    from zbui.api.app import create_app

    app = create_app(
        settings,
        site_config(devices=cfg.pop("devices", devices()), **cfg),
        verifier=HeaderVerifier(),
        background=False,
    )
    c = TestClient(app, base_url="https://zbui.test")
    c.headers.update({"X-Test-User": "viewer@example.com"})
    return c


def feed_at(c: TestClient, name: str, payload: dict[str, Any], ts: datetime) -> None:
    raw = json.dumps(payload).encode()
    c.portal.call(c.app.state.svc.ingest.handle, f"zigbee2mqtt/{name}", raw, ts)  # type: ignore[union-attr,attr-defined]


def watts(c: TestClient, readings: list[tuple[float, float]]) -> None:
    for minute, w in readings:
        feed_at(c, PLUG, {"power": w}, T0 + timedelta(minutes=minute))


def iso(ts: datetime) -> str:
    return ts.isoformat().replace("+00:00", "Z")


def ts_of(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[datetime]]:
    """The API's clock; tests may move it by assigning ``now[0]``."""
    box = [NOW]
    monkeypatch.setattr("zbui.api.routes.utcnow", lambda: box[0])
    yield box


@pytest.fixture
def client(settings: Settings, now: list[datetime]) -> Iterator[TestClient]:
    with make_client(settings) as c:
        c.portal.call(  # type: ignore[union-attr]
            c.app.state.svc.ingest.handle,  # type: ignore[attr-defined]
            "zigbee2mqtt/bridge/devices",
            json.dumps(bridge_devices()).encode(),
        )
        yield c


def cycles(c: TestClient, start: datetime, end: datetime, **params: Any) -> dict[str, Any]:
    r = c.get(
        f"/api/v1/devices/{PLUG}/cycles", params={"from": iso(start), "to": iso(end), **params}
    )
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


WINDOW = (T0, T0 + timedelta(minutes=60))


# ---------------------------------------------------------------- detection
@pytest.mark.parametrize(
    ("readings", "expected"),
    [
        pytest.param([], (0, 0, None, 0), id="empty"),
        pytest.param([(10, 1500), (20, 0)], (1, 1, 600, 600), id="wholly-inside"),
        pytest.param([(-30, 1500), (15, 0)], (0, 0, None, 900), id="running-at-from"),
        pytest.param([(50, 1500), (80, 0)], (1, 1, 1800, 600), id="running-past-to"),
        pytest.param([(50, 1500)], (1, 0, None, 600), id="still-running-now"),
        pytest.param(
            [(10, 1500), (12, 1400), (14, 1500), (20, 0), (22, 0)], (1, 1, 600, 600), id="repeats"
        ),
        pytest.param([(10, 50), (20, 0)], (0, 0, None, 0), id="at-above-is-off"),
        pytest.param([(10, 1500), (20, 50)], (1, 1, 600, 600), id="at-above-ends"),
        pytest.param([(0, 1500), (10, 0)], (1, 1, 600, 600), id="reading-at-from-is-inside"),
        pytest.param([(60, 1500), (70, 0)], (0, 0, None, 0), id="reading-at-to-is-outside"),
        pytest.param([(-40, 0), (-30, 1500)], (0, 0, None, 3600), id="state-carried-in"),
        pytest.param([(5, 1500), (15, 0)], (1, 1, 600, 600), id="no-earlier-reading-first-on"),
        pytest.param([(-30, 1500), (-20, 0)], (0, 0, None, 0), id="cycle-before-from"),
        pytest.param([(10, 0), (10, 1500), (20, 0)], (1, 1, 600, 600), id="same-ts-in-window"),
        pytest.param([(-10, 1500), (-10, 0)], (0, 0, None, 3600), id="same-ts-carried-in"),
    ],
)
def test_detection(
    client: TestClient,
    readings: list[tuple[float, float]],
    expected: tuple[int, int, float | None, float],
) -> None:
    watts(client, readings)
    r = cycles(client, *WINDOW)
    assert (r["starts"], r["completed"], r["avg_on_seconds"], r["on_seconds"]) == expected
    assert "intervals" not in r


def test_response_fields_and_intervals(client: TestClient) -> None:
    watts(client, [(-30, 1500), (15, 0), (40, 1500), (70, 0)])
    r = cycles(client, *WINDOW, intervals="true")
    assert r["device_id"] == "0x282c020000000003"
    assert (r["property"], r["above"]) == ("power", 50)
    assert (ts_of(r["from"]), ts_of(r["to"])) == WINDOW
    got = [(ts_of(i["start"]), ts_of(i["end"])) for i in r["intervals"]]
    assert got == [
        (T0, T0 + timedelta(minutes=15)),
        (T0 + timedelta(minutes=40), T0 + timedelta(minutes=60)),
    ]
    assert (r["starts"], r["completed"], r["avg_on_seconds"]) == (1, 1, 1800)


def test_on_time_clipped_at_now(client: TestClient) -> None:
    watts(client, [(10 * 60 - 20, 1500)])  # NOW - 20 min
    end = NOW + timedelta(minutes=30)
    r = cycles(client, NOW - timedelta(minutes=30), end, intervals="true")
    assert ts_of(r["to"]) == end
    assert (r["starts"], r["completed"], r["on_seconds"]) == (1, 0, 1200)
    assert [ts_of(i["end"]) for i in r["intervals"]] == [NOW]


def test_defaults_to_last_24_hours(client: TestClient) -> None:
    r = client.get(f"/api/v1/devices/{PLUG}/cycles").json()
    assert (ts_of(r["from"]), ts_of(r["to"])) == (NOW - timedelta(hours=24), NOW)


# ---------------------------------------------------------------- daily
# America/Chicago leaves DST on 2026-11-01: that local day runs 05:00Z..06:00Z next day (25 h).
NOV1 = datetime(2026, 11, 1, 5, tzinfo=UTC)
NOV2 = datetime(2026, 11, 2, 6, tzinfo=UTC)


def at(day: datetime, hours: float) -> datetime:
    return day + timedelta(hours=hours)


def daily_fixture(c: TestClient, now: list[datetime]) -> None:
    now[0] = at(NOV2, 12)  # Nov 2, 12:00 CST
    on, off = {"power": 1500}, {"power": 0}
    feed_at(c, PLUG, on, at(NOV1, 1))  # B: Nov 1 01:00 CDT, 30 min
    feed_at(c, PLUG, off, at(NOV1, 1.5))
    feed_at(c, PLUG, on, at(NOV1, 24.5))  # A: Nov 1 23:30 CST, 90 min, crosses midnight
    feed_at(c, PLUG, off, at(NOV2, 1))
    feed_at(c, PLUG, on, at(NOV2, 11))  # C: Nov 2 11:00 CST, still on
    for h, t in [(5, 2.0), (15, 4.0), (15.5, 6.0)]:
        feed_at(c, "outdoor_th", {"temperature": t}, at(NOV1, h))


def test_daily_split_attribution_and_compare(client: TestClient, now: list[datetime]) -> None:
    daily_fixture(client, now)
    r = client.get(f"/api/v1/devices/{PLUG}/cycles/daily", params={"days": 2}).json()
    assert r["timezone"] == "America/Chicago"
    assert r["compare"] == {
        "device_id": "0xa4c1380000000002",
        "property": "temperature",
        "unit": "°C",
    }
    d1, d2 = r["items"]
    assert (d1["date"], d2["date"]) == ("2026-11-01", "2026-11-02")
    assert (d1["starts"], d1["completed"], d1["avg_on_seconds"], d1["on_seconds"]) == (
        2,
        2,
        3600,
        3600,
    )
    assert (d2["starts"], d2["completed"], d2["avg_on_seconds"], d2["on_seconds"]) == (
        1,
        0,
        None,
        7200,
    )
    # Count-weighted: (2 + 4 + 6) / 3, not the mean of the hourly means (3.5).
    assert (d1["compare_min"], d1["compare_avg"], d1["compare_max"]) == (2.0, 4.0, 6.0)
    assert (d2["compare_min"], d2["compare_avg"], d2["compare_max"]) == (None, None, None)


def test_daily_matches_cycles_for_the_same_day(client: TestClient, now: list[datetime]) -> None:
    daily_fixture(client, now)
    d1 = client.get(f"/api/v1/devices/{PLUG}/cycles/daily", params={"days": 2}).json()["items"][0]
    w = cycles(client, NOV1, NOV2)
    keys = ("starts", "completed", "avg_on_seconds", "on_seconds")
    assert [w[k] for k in keys] == [d1[k] for k in keys]


def test_daily_default_is_30_days(client: TestClient) -> None:
    r = client.get(f"/api/v1/devices/{PLUG}/cycles/daily").json()
    assert len(r["items"]) == 30
    assert r["items"][-1]["date"] == "2026-03-02"


def test_daily_hidden_compare_is_never_read(settings: Settings, now: list[datetime]) -> None:
    hidden = devices(outdoor_th={"location": "porch", "hidden": True})
    with make_client(settings, devices=hidden) as c:
        c.portal.call(  # type: ignore[union-attr]
            c.app.state.svc.ingest.handle,  # type: ignore[attr-defined]
            "zigbee2mqtt/bridge/devices",
            json.dumps(bridge_devices()).encode(),
        )
        daily_fixture(c, now)
        r = c.get(f"/api/v1/devices/{PLUG}/cycles/daily", params={"days": 2}).json()
        assert r["compare"] is None
        assert r["items"][0]["compare_min"] is None
        assert c.get(f"/api/v1/devices/{PLUG}").json()["cycles"]["compare"] is None


# ---------------------------------------------------------------- device and config
def test_device_out_cycles(client: TestClient) -> None:
    plug = client.get(f"/api/v1/devices/{PLUG}").json()
    assert plug["cycles"] == {
        "property": "power",
        "above": 50,
        "compare": {"device_id": "0xa4c1380000000002", "property": "temperature"},
    }
    assert client.get("/api/v1/devices/greenhouse_th").json()["cycles"] is None


def test_unknown_compare_device_is_null(settings: Settings, now: list[datetime]) -> None:
    cfg = devices(**{PLUG: {"cycles": {**CYCLES, "compare": {"device": "nope", "property": "t"}}}})
    with make_client(settings, devices=cfg) as c:
        assert c.get(f"/api/v1/devices/{PLUG}").json()["cycles"]["compare"] is None


def test_config_cycles_fields() -> None:
    cfg = site_config(devices={"p": {"cycles": {"property": "state"}}})
    c = cfg.devices["p"].cycles
    assert c is not None and (c.property, c.above, c.compare) == ("state", 0.0, None)
    with pytest.raises(ValidationError):
        site_config(devices={"p": {"cycles": {"above": 5}}})


def test_timezone_must_be_iana() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        site_config(site={"name": "x", "timezone": "America/Chicagoo"})


def test_example_config_documents_cycles() -> None:
    from zbui.config import load_site_config

    cfg = load_site_config(REPO / "config" / "zbui.example.yaml")
    assert any(d.cycles for d in cfg.devices.values())


# ---------------------------------------------------------------- refusals
def test_refusals(client: TestClient, settings: Settings) -> None:
    url = f"/api/v1/devices/{PLUG}/cycles"
    assert client.get(url, headers={"X-Test-User": ""}).status_code == 401
    assert client.get(url, headers={"X-Test-User": "nobody@example.com"}).status_code == 403
    assert client.get("/api/v1/devices/nope/cycles").status_code == 404
    r = client.get("/api/v1/devices/greenhouse_th/cycles")
    assert r.status_code == 404 and "not configured" in r.json()["detail"]
    r = client.get("/api/v1/devices/greenhouse_th/cycles/daily")
    assert r.status_code == 404 and "not configured" in r.json()["detail"]

    def status(**params: Any) -> int:
        return client.get(url, params=params).status_code

    assert status(**{"from": "2026-03-01T00:00:00"}) == 422
    assert status(**{"from": "2026-03-02T00:00:00Z", "to": "2026-03-01T00:00:00Z"}) == 422
    assert status(**{"from": "2025-03-01T00:00:00Z", "to": "2026-03-03T00:00:00Z"}) == 422
    assert status(**{"from": "2025-03-02T00:00:00Z", "to": "2026-03-02T00:00:00Z"}) == 200
    assert (
        status(**{"from": "2026-01-01T00:00:00Z", "to": "2026-02-02T00:00:00Z", "intervals": "true"})
        == 422
    )
    assert (
        status(**{"from": "2026-01-01T00:00:00Z", "to": "2026-02-01T00:00:00Z", "intervals": "true"})
        == 200
    )
    daily = f"/api/v1/devices/{PLUG}/cycles/daily"
    assert client.get(daily, params={"days": 0}).status_code == 422
    assert client.get(daily, params={"days": 367}).status_code == 422
    assert client.get(daily, params={"days": 366}).status_code == 200


def test_hidden_device_is_404(settings: Settings, now: list[datetime]) -> None:
    cfg = devices(**{PLUG: {"hidden": True, "cycles": CYCLES}})
    with make_client(settings, devices=cfg) as c:
        assert c.get(f"/api/v1/devices/{PLUG}/cycles").status_code == 404
        assert c.get(f"/api/v1/devices/{PLUG}/cycles/daily").status_code == 404


def test_window_cap_uses_requested_values(client: TestClient) -> None:
    """366 days is measured on the requested window, not on one clipped at now."""
    url = f"/api/v1/devices/{PLUG}/cycles"
    far = {"from": iso(NOW - timedelta(days=10)), "to": iso(NOW + timedelta(days=400))}
    assert client.get(url, params=far).status_code == 422
