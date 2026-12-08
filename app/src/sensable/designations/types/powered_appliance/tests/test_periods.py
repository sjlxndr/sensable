# SPDX-License-Identifier: Apache-2.0
"""Running periods of a powered appliance, as a chart panel shades them
(docs/specs/chart-panel.md, "Running periods" and "API")."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sensable.config import Settings, load_site_config
from tests.conftest import REPO, HeaderVerifier, bridge_devices, site_config

from .conftest import needs_chart

pytestmark = needs_chart

T0 = datetime(2026, 3, 2, 12, tzinfo=UTC)
NOW = T0 + timedelta(hours=10)
PLUG = "greenhouse_plug"
PLUG_ID = "zigbee:0x282c020000000003"
HEATER = {"kind": "powered_appliance", "name": "Heater", "property": "power", "above": 50}
CHART = {
    "kind": "chart",
    "id": "temps",
    "location": "greenhouse",
    "title": "Temperatures",
    "settings": {
        "lines": [{"device": "greenhouse_th", "property": "temperature"}],
        "shade": [PLUG],
    },
}
URL = "/api/v1/panels/temps/chart"


def devices(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        PLUG: {"location": "greenhouse", "designation": HEATER},
    }
    base.update(over)
    return base


def make_client(settings: Settings, **cfg: Any) -> TestClient:
    from sensable.api.app import create_app

    app = create_app(
        settings,
        site_config(
            devices=cfg.pop("devices", devices()), panels=cfg.pop("panels", [CHART]), **cfg
        ),
        verifier=HeaderVerifier(),
        background=False,
    )
    c = TestClient(app, base_url="https://sensable.test")
    c.headers.update({"X-Test-User": "viewer@example.com"})
    return c


def feed_at(c: TestClient, name: str, payload: dict[str, Any], ts: datetime) -> None:
    raw = json.dumps(payload).encode()
    c.portal.call(c.app.state.svc.transports.handle, f"zigbee2mqtt/{name}", raw, ts)  # type: ignore[union-attr,attr-defined]


def load_bridge(c: TestClient) -> None:
    raw = json.dumps(bridge_devices()).encode()
    c.portal.call(c.app.state.svc.transports.handle, "zigbee2mqtt/bridge/devices", raw)  # type: ignore[union-attr,attr-defined]


def watts(c: TestClient, readings: list[tuple[float, float]], base: datetime = T0) -> None:
    for minute, w in readings:
        feed_at(c, PLUG, {"power": w}, base + timedelta(minutes=minute))


def iso(ts: datetime) -> str:
    return ts.isoformat().replace("+00:00", "Z")


def ts_of(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[datetime]]:
    """The API's clock; tests may move it by assigning ``now[0]``."""
    box = [NOW]
    monkeypatch.setattr("sensable.panels.kind.utcnow", lambda: box[0])
    yield box


@pytest.fixture
def client(settings: Settings, now: list[datetime]) -> Iterator[TestClient]:
    with make_client(settings) as c:
        load_bridge(c)
        yield c


def chart(c: TestClient, start: datetime, end: datetime) -> dict[str, Any]:
    r = c.get(URL, params={"from": iso(start), "to": iso(end)})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def periods(c: TestClient, start: datetime, end: datetime) -> list[tuple[datetime, datetime, bool]]:
    (shade,) = chart(c, start, end)["shade"]
    return [(ts_of(i["start"]), ts_of(i["end"]), i["ongoing"]) for i in shade["intervals"]]


def m(minutes: float, base: datetime = T0) -> datetime:
    return base + timedelta(minutes=minutes)


WINDOW = (T0, m(60))


# ---------------------------------------------------------------- detection (criterion 3)
@pytest.mark.parametrize(
    ("readings", "expected"),
    [
        pytest.param([], [], id="empty"),
        pytest.param([(10, 1500), (20, 0)], [(10, 20)], id="wholly-inside"),
        pytest.param([(-30, 1500), (15, 0)], [(0, 15)], id="running-at-from"),
        pytest.param([(50, 1500), (80, 0)], [(50, 60)], id="running-past-to"),
        pytest.param(
            [(10, 1500), (12, 1400), (14, 1500), (20, 0), (22, 0)], [(10, 20)], id="repeats"
        ),
        pytest.param([(10, 50), (20, 0)], [], id="at-above-is-off"),
        pytest.param([(10, 1500), (20, 50)], [(10, 20)], id="at-above-ends"),
        pytest.param([(0, 1500), (10, 0)], [(0, 10)], id="reading-at-from-is-inside"),
        pytest.param([(60, 1500), (70, 0)], [], id="reading-at-to-is-outside"),
        pytest.param([(-30, 1500), (-20, 0)], [], id="period-before-from"),
        pytest.param([(10, 0), (10, 1500), (20, 0)], [(10, 20)], id="same-ts-in-window"),
        pytest.param([(10, 1500), (10, 0), (20, 0)], [(10, 20)], id="same-ts-reversed"),
        pytest.param([(10, 1500), (20, 0), (40, 1500), (50, 0)], [(10, 20), (40, 50)], id="two"),
    ],
)
def test_detection(
    client: TestClient,
    readings: list[tuple[float, float]],
    expected: list[tuple[float, float]],
) -> None:
    watts(client, readings)
    assert periods(client, *WINDOW) == [(m(a), m(b), False) for a, b in expected]


def test_shade_entry_names_the_appliance_not_the_plug(client: TestClient) -> None:
    watts(client, [(10, 1500), (20, 0)])
    (shade,) = chart(client, *WINDOW)["shade"]
    assert (shade["device_id"], shade["name"]) == (PLUG_ID, "Heater")


def test_clipped_at_now_and_ongoing(client: TestClient) -> None:
    watts(client, [(-20, 1500)], base=NOW)
    end = NOW + timedelta(minutes=30)
    assert periods(client, NOW - timedelta(minutes=30), end) == [(m(-20, NOW), NOW, True)]


def test_running_at_from_and_now_is_ongoing(client: TestClient) -> None:
    watts(client, [(-60, 1500)], base=NOW)
    start = NOW - timedelta(minutes=30)
    assert periods(client, start, NOW + timedelta(minutes=30)) == [(start, NOW, True)]
    # A window ending before now: clipped at `to`, still ongoing.
    end = NOW - timedelta(minutes=10)
    assert periods(client, start, end) == [(start, end, True)]


def test_a_stale_device_ends_at_its_last_reading(client: TestClient) -> None:
    """The site's stale-after in the test config is 2 hours."""
    watts(client, [(-180, 1500), (-150, 1400)], base=NOW)
    start = NOW - timedelta(hours=4)
    assert periods(client, start, NOW) == [(m(-180, NOW), m(-150, NOW), False)]


def test_a_stale_device_running_at_from_with_no_reading_inside_is_left_out(
    client: TestClient,
) -> None:
    watts(client, [(-300, 1500)], base=NOW)
    assert periods(client, NOW - timedelta(hours=1), NOW) == []


def test_the_device_stale_after_wins_over_the_site_default(
    settings: Settings, now: list[datetime]
) -> None:
    devs = devices(**{PLUG: {"location": "greenhouse", "designation": HEATER, "stale_after": "4h"}})
    with make_client(settings, devices=devs) as c:
        load_bridge(c)
        watts(c, [(-180, 1500)], base=NOW)
        assert periods(c, NOW - timedelta(hours=4), NOW) == [(m(-180, NOW), NOW, True)]


def test_seven_days_without_a_site_default(settings: Settings, now: list[datetime]) -> None:
    with make_client(settings, alerts={"defaults": {"stale_after": None}}) as c:
        load_bridge(c)
        start = NOW - timedelta(days=7)
        watts(c, [(-8 * 24 * 60, 1500)], base=NOW)
        assert periods(c, start, NOW) == []
        watts(c, [(-6 * 24 * 60, 1400)], base=NOW)
        assert periods(c, start, NOW) == [(start, NOW, True)]


def test_binary_property(settings: Settings, now: list[datetime]) -> None:
    state = {"kind": "powered_appliance", "name": "Pump", "property": "state", "above": 0.5}
    with make_client(settings, devices=devices(**{PLUG: {"designation": state}})) as c:
        load_bridge(c)
        feed_at(c, PLUG, {"state": "ON"}, m(10))
        feed_at(c, PLUG, {"state": "OFF"}, m(20))
        (shade,) = chart(c, *WINDOW)["shade"]
        assert shade["name"] == "Pump"
        got = [(ts_of(i["start"]), ts_of(i["end"])) for i in shade["intervals"]]
        assert got == [(m(10), m(20))]


def test_defaults_to_last_24_hours(client: TestClient) -> None:
    r = client.get(URL).json()
    assert (ts_of(r["from"]), ts_of(r["to"])) == (NOW - timedelta(hours=24), NOW)


# ---------------------------------------------------------------- designation config (criterion 1)
def test_designation_loads() -> None:
    cfg = site_config(devices=devices(**{PLUG: {"designation": {**HEATER, "name": "  Heater "}}}))
    d = cfg.devices[PLUG].designation
    assert d is not None
    assert (d.kind, d.name, d.property, d.above) == ("powered_appliance", "Heater", "power", 50)
    assert cfg.devices["greenhouse_th"].designation is None


@pytest.mark.parametrize(
    "designation",
    [
        pytest.param({**HEATER, "kind": "thermostat"}, id="unknown-kind"),
        pytest.param({k: v for k, v in HEATER.items() if k != "kind"}, id="missing-kind"),
        pytest.param({**HEATER, "name": ""}, id="empty-name"),
        pytest.param({**HEATER, "name": "   "}, id="blank-name"),
        pytest.param({**HEATER, "name": "x" * 61}, id="long-name"),
        pytest.param({**HEATER, "name": "Heat\x07er"}, id="control-name"),
        pytest.param({**HEATER, "above": float("inf")}, id="infinite-above"),
        pytest.param({**HEATER, "above": float("nan")}, id="nan-above"),
        pytest.param({**HEATER, "extra": 1}, id="unknown-field"),
        pytest.param({k: v for k, v in HEATER.items() if k != "property"}, id="missing-property"),
        pytest.param({k: v for k, v in HEATER.items() if k != "above"}, id="missing-above"),
    ],
)
def test_designation_refusals(designation: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        site_config(devices=devices(**{PLUG: {"designation": designation}}))


# ---------------------------------------------------------------- refusals (criterion 5)
def test_chart_route_refusals(client: TestClient) -> None:
    assert client.get(URL, headers={"X-Test-User": ""}).status_code == 401
    assert client.get(URL, headers={"X-Test-User": "nobody@example.com"}).status_code == 403
    r = client.get("/api/v1/panels/nope/chart")
    assert r.status_code == 404 and r.json()["detail"] == "panel not found"

    def status(**params: Any) -> int:
        return client.get(URL, params=params).status_code

    assert status(**{"from": "2026-03-01T00:00:00"}) == 422
    assert status(**{"from": "2026-03-01T00:00:00Z", "to": "2026-03-02T00:00:00"}) == 422
    assert status(**{"from": "2026-03-02T00:00:00Z", "to": "2026-03-01T00:00:00Z"}) == 422
    assert status(**{"from": "2026-03-02T00:00:00Z", "to": "2026-03-02T00:00:00Z"}) == 422
    assert status(**{"from": "2025-02-28T00:00:00Z", "to": "2026-03-02T00:00:00Z"}) == 422
    assert status(**{"from": "2025-03-01T00:00:00Z", "to": "2026-03-02T00:00:00Z"}) == 200


def test_window_cap_uses_requested_values(client: TestClient) -> None:
    """366 days is measured on the requested window, not on one clipped at now."""
    far = {"from": iso(NOW - timedelta(days=10)), "to": iso(NOW + timedelta(days=400))}
    assert client.get(URL, params=far).status_code == 422


def test_example_config_designates_the_heater() -> None:
    cfg = load_site_config(REPO / "config" / "sensable.example.yaml")
    d = cfg.devices["greenhouse_plug"].designation
    assert d is not None
    assert (d.kind, d.name, d.property, d.above) == ("powered_appliance", "Heater", "power", 50)
