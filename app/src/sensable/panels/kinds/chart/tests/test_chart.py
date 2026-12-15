# SPDX-License-Identifier: Apache-2.0
"""Chart panels on locations and designations on devices (docs/specs/chart-panel.md), on the
panel core of docs/specs/location-panels.md."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import create_async_engine

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig, load_site_config
from sensable.storage.tables import audit_log
from tests.conftest import REPO, HeaderVerifier, site_config
from tests.transports import DEVICES, ID, TRANSPORTS, devices, listed, report

from .. import KIND as CHART
from .conftest import needs_appliance

pytestmark = needs_appliance

H = {"X-Requested-With": "sensable"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
OPERATOR = {**H, "X-Test-User": "op@example.com"}
TH = ID["greenhouse_th"]  # greenhouse_th
OUTDOOR = ID["outdoor_th"]  # outdoor_th
PLUG = ID["greenhouse_plug"]  # greenhouse_plug
NOBODY = "bench:ffffffffffffffff"
NOW = datetime(2026, 3, 2, 22, tzinfo=UTC)

HEATER: dict[str, Any] = {
    "kind": "powered_appliance",
    "name": "Heater",
    "property": "power",
    "above": 50,
}
TEMPS: dict[str, Any] = {
    "kind": "chart",
    "id": "temps",
    "location": "greenhouse",
    "title": "Temperatures",
    "settings": {
        "lines": [
            {"device": "greenhouse_th", "property": "temperature"},
            {"device": "outdoor_th", "property": "temperature", "label": "Outdoors"},
        ],
        "shade": ["greenhouse_plug"],
    },
}


def temps(**over: Any) -> dict[str, Any]:
    settings = {**TEMPS["settings"], **over.pop("settings", {})}
    return {**TEMPS, "settings": settings, **over}


def line(device: str, prop: str = "temperature", **over: Any) -> dict[str, Any]:
    return {"device": device, "property": prop, **over}


def config(
    panels: list[dict[str, Any]] | None = None,
    devices: dict[str, Any] | None = None,
    **over: Any,
) -> SiteConfig:
    base: dict[str, Any] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        "greenhouse_plug": {"location": "greenhouse", "designation": HEATER},
    }
    base.update(devices or {})
    return site_config(devices=base, panels=[TEMPS] if panels is None else panels, **over)


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(
        settings,
        cfg or config(),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        devices(c)
        yield c


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[datetime]]:
    box = [NOW]
    monkeypatch.setattr("sensable.panels.kind.utcnow", lambda: box[0])
    yield box


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def switch(c: TestClient) -> Any:
    return c.post("/api/v1/device-settings/import", headers=H)


def preview(c: TestClient) -> Any:
    return c.get("/api/v1/device-settings/import")


def switch_locations(c: TestClient) -> None:
    assert c.post("/api/v1/locations/import", headers=H).status_code == 200


def patch(c: TestClient, dev: str, b: dict[str, Any], headers: dict[str, str] = H) -> Any:
    return c.patch(f"/api/v1/devices/{dev}/settings", json=b, headers=headers)


def hide(c: TestClient, dev: str, hidden: bool = True) -> None:
    r = patch(c, dev, {"hidden": hidden})
    assert r.status_code == 200, r.text


def designate(c: TestClient, dev: str, d: dict[str, Any] | None) -> None:
    r = patch(c, dev, {"designation": d})
    assert r.status_code == 200, r.text


def listing(c: TestClient, headers: dict[str, str] | None = None, **params: Any) -> Any:
    r = c.get("/api/v1/panels", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def ids(c: TestClient, **params: Any) -> list[str]:
    return [p["id"] for p in listing(c, **params)]


def panel(c: TestClient, pid: str, headers: dict[str, str] | None = None) -> Any:
    r = c.get(f"/api/v1/panels/{pid}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def chart(
    c: TestClient, pid: str = "temps", headers: dict[str, str] | None = None, **p: Any
) -> Any:
    r = c.get(f"/api/v1/panels/{pid}/chart", params=p, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def body(settings: dict[str, Any] | None = None, **over: Any) -> dict[str, Any]:
    b: dict[str, Any] = {
        "kind": "chart",
        "location_id": "greenhouse",
        "title": "Humidity",
        "settings": {"lines": [line(TH, "humidity")], "shade": [PLUG], **(settings or {})},
    }
    b.update(over)
    return b


def validated(b: dict[str, Any]) -> dict[str, Any]:
    """A body as the route hands it to the writer: its settings validated with the kind's model."""
    return {**b, "settings": CHART.SettingsIn.model_validate(b["settings"])}


def put_body(settings: dict[str, Any] | None = None, **over: Any) -> dict[str, Any]:
    b = body(settings, **over)
    if "kind" not in over:
        del b["kind"]
    return b


def add(c: TestClient, b: dict[str, Any], headers: dict[str, str] = H) -> Any:
    return c.post("/api/v1/panels", json=b, headers=headers)


def put(c: TestClient, pid: str, b: dict[str, Any], headers: dict[str, str] = H) -> Any:
    return c.put(f"/api/v1/panels/{pid}", json=b, headers=headers)


def delete(c: TestClient, pid: str, headers: dict[str, str] = H) -> Any:
    return c.delete(f"/api/v1/panels/{pid}", headers=headers)


def order(c: TestClient, loc: str, pids: list[str], headers: dict[str, str] = H) -> Any:
    return c.put(f"/api/v1/locations/{loc}/panel-order", json={"ids": pids}, headers=headers)


def named(r: Any) -> str:
    """The field a 422 names: the API's detail, or the request validation error's location."""
    j = r.json()
    if j.get("errors"):
        return ".".join(str(x) for x in j["errors"][0]["loc"] if x != "body")
    return str(j["detail"])


def audits(c: TestClient, action: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            q = sa.select(audit_log).where(audit_log.c.action == action).order_by(audit_log.c.id)
            return [dict(r) for r in (await conn.execute(q)).mappings().all()]

    return c.portal.call(go)  # type: ignore[union-attr]


def capture_bus(c: TestClient) -> list[str]:
    seen: list[str] = []
    bus = svc(c).bus
    real = bus.publish

    def pub(event: str, data: dict[str, Any]) -> None:
        seen.append(event)
        real(event, data)

    bus.publish = pub
    return seen


def handle(c: TestClient, name: str, payload: dict[str, Any], at: datetime) -> None:
    report(c, ID[name], payload, at=at)


def iso(ts: datetime) -> str:
    return ts.isoformat().replace("+00:00", "Z")


def lines_of(p: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return [(x["device"], x["property"], x["available"]) for x in p["settings"]["lines"]]


def shade_of(p: dict[str, Any]) -> list[tuple[str, bool]]:
    return [(x["device"], x["available"]) for x in p["settings"]["shade"]]


# ---------------------------------------------------------------- config (criteria 1, 4)
def test_config_chart_panel_defaults() -> None:
    cfg = site_config(
        panels=[
            {
                "kind": "chart",
                "location": "greenhouse",
                "title": "  Well Pump #2 ",
                "settings": {"lines": [{"device": "greenhouse_th", "property": "humidity"}]},
            },
            {
                "kind": "chart",
                "location": "greenhouse",
                "title": "!!!",
                "settings": {"lines": [line("greenhouse_th", label="  Inside ")]},
            },
        ]
    )
    a, b = cfg.panels
    assert (a.kind, a.id, a.location, a.title) == (
        "chart",
        "well-pump-2",
        "greenhouse",
        "  Well Pump #2 ",
    )
    assert [(x.device, x.property, x.label) for x in a.settings.lines] == [
        ("greenhouse_th", "humidity", None)
    ]
    assert a.settings.shade == []
    assert b.id == "panel" and b.settings.lines[0].label == "Inside"
    assert site_config().panels == []


def test_config_limits_accepted() -> None:
    many = [line("greenhouse_th", f"p{i}") for i in range(16)]
    shade = [f"plug{i}" for i in range(8)]
    p = temps(id="a" * 63, title="x" * 60, settings={"lines": many, "shade": shade})
    (c,) = site_config(panels=[p]).panels
    assert (len(c.settings.lines), len(c.settings.shade)) == (16, 8)


def test_config_panel_location_is_not_checked_at_load() -> None:
    (p,) = site_config(panels=[temps(location="shed")]).panels
    assert p.location == "shed"


def test_units_are_not_checked_at_load() -> None:
    lines = [
        line("greenhouse_th"),
        line("greenhouse_th", "humidity"),
        line("greenhouse_th", "battery"),
    ]
    (p,) = site_config(panels=[temps(settings={"lines": lines})]).panels
    assert len(p.settings.lines) == 3


@pytest.mark.parametrize(
    "panels",
    [
        pytest.param([temps(), temps()], id="dup-id"),
        pytest.param([{k: v for k, v in TEMPS.items() if k != "kind"}], id="missing-kind"),
        pytest.param([temps(kind="cycles")], id="cycles-kind"),
        pytest.param([temps(kind="gauge")], id="unknown-kind"),
        pytest.param([temps(id="Temps")], id="bad-id"),
        pytest.param([{k: v for k, v in TEMPS.items() if k != "location"}], id="missing-location"),
        pytest.param([temps(title="")], id="empty-title"),
        pytest.param([temps(title="x" * 61)], id="long-title"),
        pytest.param([temps(extra=1)], id="unknown-field"),
        pytest.param([temps(settings={"lines": []})], id="no-lines"),
        pytest.param([temps(settings={"lines": None})], id="null-lines"),
        pytest.param([{**TEMPS, "settings": {"shade": []}}], id="missing-lines"),
        pytest.param(
            [temps(settings={"lines": [line("greenhouse_th", f"p{i}") for i in range(17)]})],
            id="17-lines",
        ),
        pytest.param(
            [temps(settings={"lines": [line("greenhouse_th"), line("greenhouse_th")]})],
            id="dup-line",
        ),
        pytest.param([temps(settings={"shade": [f"p{i}" for i in range(9)]})], id="9-shade"),
        pytest.param([temps(settings={"shade": ["greenhouse_plug"] * 2})], id="dup-shade"),
        pytest.param(
            [temps(settings={"lines": [line("greenhouse_th", label="")]})], id="empty-label"
        ),
        pytest.param(
            [temps(settings={"lines": [line("greenhouse_th", label=" ")]})], id="blank-label"
        ),
        pytest.param(
            [temps(settings={"lines": [line("greenhouse_th", label="x" * 61)]})], id="long-label"
        ),
        pytest.param(
            [temps(settings={"lines": [line("greenhouse_th", label="a\x00b")]})], id="control-label"
        ),
        pytest.param(
            [temps(settings={"lines": [line("greenhouse_th", x=1)]})], id="unknown-line-field"
        ),
        pytest.param(
            [temps(settings={"lines": [{"device": "greenhouse_th"}]})], id="missing-property"
        ),
        pytest.param([temps(settings={"below": 5})], id="unknown-settings-field"),
        pytest.param([temps(settings={"device": "greenhouse_plug"})], id="cycles-settings"),
        pytest.param([{k: v for k, v in TEMPS.items() if k != "settings"}], id="missing-settings"),
    ],
)
def test_config_panel_refusals(panels: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        site_config(panels=panels)


def test_device_panels_key_is_removed() -> None:
    with pytest.raises(ValidationError, match="panels"):
        site_config(devices={"greenhouse_plug": {"panels": []}})


def test_example_config_charts_the_greenhouse() -> None:
    cfg = load_site_config(REPO / "config" / "sensable.example.yaml")
    (p,) = cfg.panels
    assert (p.kind, p.location) == ("chart", "greenhouse")
    assert [(x.device, x.property) for x in p.settings.lines] == [
        ("greenhouse_th", "temperature"),
        ("outdoor_th", "temperature"),
    ]
    assert p.settings.shade == ["greenhouse_plug"]


# ---------------------------------------------------------------- reader and order
def mixed() -> list[dict[str, Any]]:
    return [
        temps(id="porch-a", location="porch", title="Porch A"),
        temps(id="gh-b", title="GH B"),
        temps(id="zz", location="shed", title="ZZ"),
        temps(id="gh-a", title="GH A"),
        temps(id="aa", location="barn", title="AA"),
    ]


def test_order_follows_the_layout_in_both_modes(settings: Settings) -> None:
    with stack(settings, config(mixed())) as c:
        expected = ["gh-b", "gh-a", "porch-a", "aa", "zz"]
        assert ids(c) == expected
        assert ids(c, location="greenhouse") == ["gh-b", "gh-a"]
        assert switch(c).status_code == 200
        assert ids(c) == expected
        switch_locations(c)
        r = c.put("/api/v1/locations/order", json={"ids": ["porch", "greenhouse"]}, headers=H)
        assert r.status_code == 204
        assert ids(c) == ["porch-a", "gh-b", "gh-a", "aa", "zz"]


def test_panels_and_designations_survive_a_restart_and_ignored_config_is_logged(
    settings: Settings, caplog: Any
) -> None:
    with stack(settings, config(mixed())) as c:
        switch(c)
        assert delete(c, "gh-b").status_code == 204
        designate(c, PLUG, {**HEATER, "name": "Space heater"})
    caplog.clear()
    with caplog.at_level(logging.WARNING), stack(settings, config(mixed())) as c:
        assert ids(c) == ["gh-a", "porch-a", "aa", "zz"]
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"]["name"] == "Space heater"
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert sum("5 panels" in m and "no longer" in m for m in msgs) == 1, msgs
    assert sum("1 designation" in m for m in msgs) == 1, msgs


def test_unplaced_panels_are_logged_at_start(settings: Settings, caplog: Any) -> None:
    with caplog.at_level(logging.WARNING), stack(settings, config(mixed())):
        pass
    # Unresolved references have their own warning (sensable.config_refs).
    msgs = [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING and r.name != "sensable.config_refs"
    ]
    for pid, loc in (("aa", "barn"), ("zz", "shed")):
        assert any(pid in m and loc in m for m in msgs), (pid, msgs)
    assert not any("gh-a" in m for m in msgs)


# ---------------------------------------------------------------- list and read
SETTINGS_OUT = {
    "lines": [
        {"device": TH, "property": "temperature", "label": None, "color": None, "available": True},
        {
            "device": OUTDOOR,
            "property": "temperature",
            "label": "Outdoors",
            "color": None,
            "available": True,
        },
    ],
    "shade": [{"device": PLUG, "name": "Heater", "available": True}],
}


def test_list_and_read(settings: Settings) -> None:
    with stack(settings) as c:
        expected = {
            "kind": "chart",
            "installed": True,
            "id": "temps",
            "location_id": "greenhouse",
            "title": "Temperatures",
            "available": True,
            "placed": True,
            "settings": SETTINGS_OUT,
        }
        assert listing(c, headers=VIEWER) == [expected]
        assert listing(c, location="greenhouse") == [expected]
        assert listing(c, location="porch") == []
        assert panel(c, "temps", VIEWER) == expected
        r = c.get("/api/v1/panels", params={"location": "shed"})
        assert r.status_code == 404 and r.json()["detail"] == "location not found"
        r = c.get("/api/v1/panels/nope")
        assert r.status_code == 404 and r.json()["detail"] == "panel not found"


def test_unplaced_panel_is_listed_and_not_placed(settings: Settings) -> None:
    with stack(settings, config([temps(location="shed")])) as c:
        (p,) = listing(c)
        assert (p["location_id"], p["placed"], p["available"]) == ("shed", False, True)
        assert listing(c, location="greenhouse") == []


# ---------------------------------------------------------------- availability (criterion 6)
@pytest.mark.parametrize("mode", ["config", "database"])
def test_a_hidden_line_is_left_out_and_leaks_nothing(
    settings: Settings, now: list[datetime], mode: str
) -> None:
    devices = {"greenhouse_th": {"location": "greenhouse", "hidden": True}}
    with stack(settings, config(devices=devices if mode == "config" else None)) as c:
        handle(c, "greenhouse_th", {"temperature": 31.7}, NOW - timedelta(minutes=5))
        handle(c, "outdoor_th", {"temperature": 2.5}, NOW - timedelta(minutes=5))
        if mode == "database":
            switch(c)
            hide(c, TH)
        for who in (VIEWER, OPERATOR):
            p = panel(c, "temps", who)
            assert p["available"] is True
            assert lines_of(p) == [(OUTDOOR, "temperature", True)]
            body_ = chart(c, headers=who)
            assert [x["device_id"] for x in body_["lines"]] == [OUTDOOR]
            assert body_["lines"][0]["axis"] == "left"
            for text in (json.dumps(p), json.dumps(body_), json.dumps(listing(c, headers=who))):
                assert TH not in text and "31.7" not in text
        admin = panel(c, "temps")
        assert lines_of(admin) == [(TH, "temperature", False), (OUTDOOR, "temperature", True)]
        assert TH not in json.dumps(chart(c))


def test_every_line_hidden_makes_the_panel_unavailable(settings: Settings) -> None:
    devices = {
        "greenhouse_th": {"location": "greenhouse", "hidden": True},
        "outdoor_th": {"location": "porch", "hidden": True},
    }
    with stack(settings, config(devices=devices)) as c:
        for who in (VIEWER, H):
            p = panel(c, "temps", who)
            assert p["available"] is False
            r = c.get("/api/v1/panels/temps/chart", headers=who)
            assert r.status_code == 404 and r.json()["detail"] == "panel's devices are unavailable"
            assert TH not in r.text and OUTDOOR not in r.text
        assert panel(c, "temps", VIEWER)["settings"] is None
        assert [a for _, _, a in lines_of(panel(c, "temps"))] == [False, False]


@pytest.mark.parametrize("why", ["hidden", "undesignated", "outside", "unknown"])
def test_an_unavailable_shade_entry_is_left_out(
    settings: Settings, now: list[datetime], why: str
) -> None:
    plug: dict[str, Any] = {"location": "greenhouse", "designation": HEATER}
    if why == "hidden":
        plug["hidden"] = True
    if why == "undesignated":
        plug = {"location": "greenhouse"}
    panels = [temps(settings={"shade": ["old_plug"]})] if why == "unknown" else None
    with stack(settings, config(panels, devices={"greenhouse_plug": plug})) as c:
        if why == "outside":
            listed(c, [d["id"] for d in DEVICES if d["id"] != PLUG])
        handle(c, "greenhouse_plug", {"power": 1500}, NOW - timedelta(minutes=5))
        assert chart(c, headers=VIEWER)["shade"] == []
        assert panel(c, "temps", VIEWER)["settings"]["shade"] == []
        (entry,) = panel(c, "temps")["settings"]["shade"]
        assert entry["available"] is False
        assert entry["device"] == ("old_plug" if why == "unknown" else PLUG)
        assert entry["name"] == ("Heater" if why in ("hidden", "outside") else None)


def test_a_line_outside_the_device_list_is_unavailable(settings: Settings) -> None:
    with stack(settings) as c:
        listed(c, [d["id"] for d in DEVICES if d["id"] != TH])
        assert lines_of(panel(c, "temps"))[0] == (TH, "temperature", False)
        assert [x["device"] for x in panel(c, "temps", VIEWER)["settings"]["lines"]] == [OUTDOOR]


def test_an_unresolved_config_device_is_shown_as_written_to_admins(settings: Settings) -> None:
    lines = [line("old_th"), line("outdoor_th")]
    with stack(settings, config([temps(settings={"lines": lines})])) as c:
        assert lines_of(panel(c, "temps"))[0] == ("old_th", "temperature", False)
        assert len(panel(c, "temps", VIEWER)["settings"]["lines"]) == 1


def test_config_rules_that_need_a_device_apply_at_read(settings: Settings) -> None:
    lines = [
        line("greenhouse_th"),  # °C, left
        line("greenhouse_th", "humidity"),  # %, right
        line("greenhouse_plug", "power"),  # W: a third unit
        line("greenhouse_plug", "state"),  # binary: not numeric
        line("outdoor_th", "nope"),  # not reported
        line(TH),  # the first line again, by IEEE address
        line("outdoor_th"),  # °C, left
    ]
    shade = ["greenhouse_plug", PLUG]
    with stack(settings, config([temps(settings={"lines": lines, "shade": shade})])) as c:
        admin = panel(c, "temps")
        assert [a for _, _, a in lines_of(admin)] == [True, True, False, False, False, False, True]
        assert [a for _, a in shade_of(admin)] == [True, False]
        got = [(x["device_id"], x["property"], x["axis"]) for x in chart(c)["lines"]]
        assert got == [
            (TH, "temperature", "left"),
            (TH, "humidity", "right"),
            (OUTDOOR, "temperature", "left"),
        ]
        assert len(chart(c)["shade"]) == 1


def test_axes_are_counted_over_every_line(settings: Settings) -> None:
    lines = [line("greenhouse_th", "humidity"), line("outdoor_th")]
    devices = {"greenhouse_th": {"location": "greenhouse", "hidden": True}}
    with stack(settings, config([temps(settings={"lines": lines})], devices=devices)) as c:
        ((dev, axis),) = [(x["device_id"], x["axis"]) for x in chart(c)["lines"]]
        assert (dev, axis) == (OUTDOOR, "right")


# ---------------------------------------------------------------- chart route (criterion 5)
def test_chart_answers_lines_and_shading(settings: Settings, now: list[datetime]) -> None:
    lines = [
        line("greenhouse_th"),
        line("greenhouse_th", "humidity"),
        line("outdoor_th", label="Outdoors"),
    ]
    with stack(settings, config([temps(settings={"lines": lines})])) as c:
        handle(c, "greenhouse_th", {"temperature": 12.5, "humidity": 70}, NOW - timedelta(hours=2))
        handle(c, "outdoor_th", {"temperature": -3}, NOW - timedelta(hours=1))
        handle(c, "greenhouse_plug", {"power": 1500}, NOW - timedelta(minutes=90))
        handle(c, "greenhouse_plug", {"power": 0}, NOW - timedelta(minutes=30))
        j = chart(c, headers=VIEWER)
        assert j["panel_id"] == "temps"
        assert (j["from"], j["to"]) == (iso(NOW - timedelta(hours=24)), iso(NOW))
        got = [
            (x["device_id"], x["property"], x["label"], x["unit"], x["axis"], x["resolution"])
            for x in j["lines"]
        ]
        assert got == [
            (TH, "temperature", "Greenhouse sensor temperature", "°C", "left", "raw"),
            (TH, "humidity", "Greenhouse sensor humidity", "%", "right", "raw"),
            (OUTDOOR, "temperature", "Outdoors", "°C", "left", "raw"),
        ]
        assert [p["value"] for p in j["lines"][0]["items"]] == [12.5]
        assert [p["value"] for p in j["lines"][2]["items"]] == [-3]
        (shade,) = j["shade"]
        assert (shade["device_id"], shade["name"]) == (PLUG, "Heater")
        assert shade["intervals"] == [
            {
                "start": iso(NOW - timedelta(minutes=90)),
                "end": iso(NOW - timedelta(minutes=30)),
                "ongoing": False,
            }
        ]


def test_each_shade_entry_answers_its_own_periods_in_order(
    settings: Settings, now: list[datetime]
) -> None:
    damp = {"kind": "powered_appliance", "name": "Mister", "property": "humidity", "above": 80}
    th = {"location": "greenhouse", "label": "Greenhouse sensor", "designation": damp}
    shaded = temps(settings={"shade": ["greenhouse_th", "greenhouse_plug"]})
    with stack(settings, config([shaded], devices={"greenhouse_th": th})) as c:
        handle(c, "greenhouse_th", {"humidity": 90}, NOW - timedelta(hours=3))
        handle(c, "greenhouse_th", {"humidity": 60}, NOW - timedelta(hours=2))
        handle(c, "greenhouse_plug", {"power": 1500}, NOW - timedelta(minutes=90))
        handle(c, "greenhouse_plug", {"power": 0}, NOW - timedelta(minutes=30))
        j = chart(c, headers=VIEWER)
        got = [(x["device_id"], x["name"], x["intervals"]) for x in j["shade"]]

        def period(a: timedelta, b: timedelta) -> dict[str, Any]:
            return {"start": iso(NOW - a), "end": iso(NOW - b), "ongoing": False}

        assert got == [
            (TH, "Mister", [period(timedelta(hours=3), timedelta(hours=2))]),
            (PLUG, "Heater", [period(timedelta(minutes=90), timedelta(minutes=30))]),
        ]


def test_an_unlabeled_line_takes_the_device_label(settings: Settings) -> None:
    with stack(settings) as c:
        assert [x["label"] for x in chart(c)["lines"]] == ["Greenhouse sensor", "Outdoors"]


def test_a_long_window_is_hourly(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        handle(c, "greenhouse_th", {"temperature": 10}, NOW - timedelta(days=3, minutes=10))
        handle(c, "greenhouse_th", {"temperature": 14}, NOW - timedelta(days=3, minutes=20))
        start = NOW - timedelta(days=7)
        j = chart(c, **{"from": iso(start), "to": iso(NOW)})
        first = j["lines"][0]
        assert first["resolution"] == "hour"
        (pt,) = first["items"]
        assert (pt["value"], pt["min"], pt["max"], pt["count"]) == (12, 10, 14, 2)


def test_a_full_year_is_not_cut_short(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        start = NOW - timedelta(days=366)
        handle(c, "greenhouse_th", {"temperature": 1}, start + timedelta(minutes=30))
        handle(c, "greenhouse_th", {"temperature": 2}, NOW - timedelta(minutes=30))
        items = chart(c, **{"from": iso(start), "to": iso(NOW)})["lines"][0]["items"]
        assert [p["value"] for p in items] == [1, 2]


def test_a_crowded_raw_line_falls_back_to_hourly(
    settings: Settings, now: list[datetime], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sensable.panels.kinds.chart.route.CHART_RAW_LIMIT", 3)
    with stack(settings) as c:
        for i in range(4):
            handle(c, "greenhouse_th", {"temperature": i}, NOW - timedelta(minutes=50 - i))
        handle(c, "outdoor_th", {"temperature": 5}, NOW - timedelta(minutes=50))
        a, b = chart(c)["lines"]
        assert (a["resolution"], len(a["items"])) == ("hour", 1)
        assert (b["resolution"], len(b["items"])) == ("raw", 1)


# ---------------------------------------------------------------- a pruned short window
# (docs/specs/pruned-raw-window.md)
HOUR = timedelta(hours=1)


def hourly_readings(c: TestClient, first: datetime, hours: int) -> None:
    """One temperature reading at half past each hour, starting at `first`'s hour."""
    for i in range(hours):
        handle(c, "greenhouse_th", {"temperature": float(i)}, first + i * HOUR + HOUR / 2)


def roll_up_and_prune(c: TestClient, keep: timedelta | None) -> None:
    """Roll up to `NOW`, then, with `keep`, prune readings older than `NOW - keep`."""
    c.portal.call(svc(c).storage.rollup, NOW)  # type: ignore[union-attr]
    if keep is not None:
        c.portal.call(svc(c).storage.prune, timedelta(days=3650), keep, NOW)  # type: ignore[union-attr]


def first_line(c: TestClient, start: datetime, end: datetime) -> Any:
    return chart(c, **{"from": iso(start), "to": iso(end)})["lines"][0]


@pytest.mark.parametrize(
    ("days_back", "days"),
    [(5, 1), (3, 2)],
    ids=["wholly past the cutoff", "straddling the cutoff"],
)
def test_a_pruned_short_window_answers_hourly(
    settings: Settings, now: list[datetime], days_back: int, days: int
) -> None:
    # Criteria 1 and 2.
    start = NOW - timedelta(days=days_back)
    with stack(settings) as c:
        hourly_readings(c, start, 24 * days)
        roll_up_and_prune(c, timedelta(days=2))
        x = first_line(c, start, start + timedelta(days=days))
        assert x["resolution"] == "hour"
        assert [(p["ts"], p["count"]) for p in x["items"]] == [
            (iso(start + i * HOUR), 1) for i in range(24 * days)
        ]


@pytest.mark.parametrize(
    ("readings", "back"),
    [
        ([timedelta(hours=20 - i, minutes=-30) for i in range(20)], timedelta(days=1)),
        ([timedelta(hours=23, minutes=30), timedelta(hours=5, minutes=30)], timedelta(days=1)),
        (
            [timedelta(hours=23, minutes=50), timedelta(hours=18, minutes=30)],
            timedelta(hours=23, minutes=45),
        ),
        ([timedelta(days=10)], timedelta(days=1)),
    ],
    ids=["first reading inside", "hours without a reading", "from mid-hour", "nothing"],
)
def test_a_short_window_nothing_was_pruned_from_stays_raw(
    settings: Settings, now: list[datetime], readings: list[timedelta], back: timedelta
) -> None:
    # Criterion 3: each reading is that long before NOW; the window is the last `back`.
    with stack(settings) as c:
        for i, age in enumerate(readings):
            handle(c, "greenhouse_th", {"temperature": float(i)}, NOW - age)
        roll_up_and_prune(c, None)
        x = first_line(c, NOW - back, NOW)
        assert x["resolution"] == "raw"
        assert [p["ts"] for p in x["items"]] == sorted(
            iso(NOW - age) for age in readings if age <= back
        )


# ---------------------------------------------------------------- panel writes (criterion 7)
def test_add_change_move_order_remove(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, body(title="  Humidity  "))
        assert r.status_code == 201, r.text
        assert r.json() == {
            "kind": "chart",
            "installed": True,
            "id": "humidity",
            "location_id": "greenhouse",
            "title": "Humidity",
            "available": True,
            "placed": True,
            "settings": {
                "lines": [
                    {
                        "device": TH,
                        "property": "humidity",
                        "label": None,
                        "color": None,
                        "available": True,
                    }
                ],
                "shade": [{"device": PLUG, "name": "Heater", "available": True}],
            },
        }
        assert add(c, body(location_id="porch")).json()["id"] == "humidity-2"
        assert add(c, body(title="!!!", settings={"shade": []})).json()["id"] == "panel"
        assert ids(c, location="greenhouse") == ["temps", "humidity", "panel"]
        lines = [line(TH, "humidity", label="Inside"), line(OUTDOOR, "humidity")]
        r = put(c, "humidity", put_body(title="Air", settings={"lines": lines, "shade": []}))
        assert r.status_code == 200, r.text
        assert r.json()["title"] == "Air"
        assert [x["label"] for x in r.json()["settings"]["lines"]] == ["Inside", None]
        assert r.json()["settings"]["shade"] == []
        assert ids(c, location="greenhouse") == ["temps", "humidity", "panel"]  # kept its place
        r = put(c, "humidity", put_body(title="Air", location_id="porch"))
        assert r.json()["location_id"] == "porch"
        assert ids(c, location="porch") == ["humidity-2", "humidity"]
        assert order(c, "porch", ["humidity", "humidity-2"]).status_code == 204
        assert ids(c, location="porch") == ["humidity", "humidity-2"]
        assert delete(c, "humidity-2").status_code == 204
        assert ids(c) == ["temps", "panel", "humidity"]
        assert c.get("/api/v1/panels/humidity-2").status_code == 404
        assert c.get("/api/v1/panels/humidity/chart").status_code == 200


def test_put_keeps_unchanged_unavailable_entries(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        hide(c, TH)
        designate(c, PLUG, None)
        settings_ = {
            "lines": [line(TH), line(OUTDOOR, label="Out")],
            "shade": [PLUG],
        }
        r = put(c, "temps", put_body(title="Renamed", settings=settings_))
        assert r.status_code == 200, r.text
        p = panel(c, "temps")
        assert p["title"] == "Renamed"
        assert lines_of(p) == [(TH, "temperature", False), (OUTDOOR, "temperature", True)]
        assert shade_of(p) == [(PLUG, False)]
        hide(c, TH, False)
        designate(c, PLUG, HEATER)
        p = panel(c, "temps")
        assert lines_of(p)[0] == (TH, "temperature", True) and shade_of(p) == [(PLUG, True)]


def test_put_refuses_a_new_unavailable_entry(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        hide(c, TH)
        r = put(c, "temps", put_body(settings={"lines": [line(TH, "humidity")]}))
        assert r.status_code == 422 and named(r).startswith("settings.lines.0.device"), r.text


def test_kind_cannot_change(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = put(c, "temps", put_body(kind="chart"))
        assert r.status_code == 422 and named(r) == "kind"


def test_writes_are_refused_in_config_mode(settings: Settings) -> None:
    with stack(settings) as c:
        rs = [
            add(c, body()),
            put(c, "temps", put_body()),
            delete(c, "temps"),
            order(c, "greenhouse", ["temps"]),
            patch(c, PLUG, {"designation": None}),
        ]
        assert [r.status_code for r in rs] == [409] * 5
        assert all("device-settings/import" in r.json()["detail"] for r in rs)
        assert ids(c) == ["temps"]


def test_unknown_panel_and_location_on_writes(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for r in (put(c, "nope", put_body()), delete(c, "nope")):
            assert r.status_code == 404 and r.json()["detail"] == "panel not found"
        r = order(c, "shed", [])
        assert r.status_code == 404 and r.json()["detail"] == "location not found"


def test_each_write_publishes_site(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        seen = capture_bus(c)
        add(c, body())
        put(c, "humidity", put_body(title="Air"))
        order(c, "greenhouse", ["humidity", "temps"])
        delete(c, "humidity")
        designate(c, PLUG, None)
        add(c, body(title=""))  # refused: no event
        assert seen.count("site") == 5
        assert ids(c) == ["temps"]


def test_writes_are_audited(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, body())
        put(c, "humidity", put_body(settings={"shade": []}))
        order(c, "greenhouse", ["humidity", "temps"])
        delete(c, "humidity")
        designate(c, PLUG, {**HEATER, "name": "Space heater"})
        for action, target, detail in [
            ("panel.create", "humidity", {"id": "humidity", "kind": "chart", "title": "Humidity"}),
            ("panel.update", "humidity", {"location_id": "greenhouse", "title": "Humidity"}),
            ("panel.order", "greenhouse", {"ids": ["humidity", "temps"]}),
            ("panel.delete", "humidity", None),
        ]:
            (row,) = audits(c, action)
            assert (row["actor"], row["target"]) == ("admin@example.com", target), action
            if detail is None:
                assert row["detail"] is None
            else:
                assert detail.items() <= row["detail"].items(), (action, row["detail"])
        assert audits(c, "panel.update")[0]["detail"]["settings"]["shade"] == []
        (row,) = audits(c, "device.settings")
        assert row["target"] == PLUG
        assert row["detail"] == {"designation": {**HEATER, "name": "Space heater", "above": 50.0}}


def test_concurrent_adds_take_the_locks(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        admin = svc(c).device_settings_admin

        async def both() -> list[Any]:
            return await asyncio.gather(
                admin.add_panel("admin@example.com", validated(body())),
                admin.add_panel("admin@example.com", validated(body())),
            )

        c.portal.call(both)  # type: ignore[union-attr]
        assert sorted(ids(c)) == ["humidity", "humidity-2", "temps"]


def test_a_write_holds_the_locations_lock_then_the_settings_lock(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        s = svc(c)

        async def go() -> list[bool]:
            seen: list[bool] = []
            real = s.storage.save_panels

            async def spy(rows: Any) -> None:
                seen.extend([s.locations.lock.locked(), s.device_settings_admin.lock.locked()])
                await real(rows)

            s.storage.save_panels = spy
            await s.device_settings_admin.add_panel("admin@example.com", validated(body()))
            s.storage.save_panels = real
            return seen

        assert c.portal.call(go) == [True, True]  # type: ignore[union-attr]


def test_a_failed_commit_leaves_the_panels_as_they_were(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with stack(settings) as c:
        switch(c)
        storage = svc(c).storage

        async def fail(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("database gone")

        real = storage.save_panels
        monkeypatch.setattr(storage, "save_panels", fail)
        with pytest.raises(RuntimeError):
            c.portal.call(
                svc(c).device_settings_admin.add_panel, "admin@example.com", validated(body())
            )  # type: ignore[union-attr]
        assert ids(c) == ["temps"]
        monkeypatch.setattr(storage, "save_panels", real)
        assert add(c, body()).status_code == 201  # the locks were released


def test_titles_labels_and_names_keep_markup_verbatim(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        mark = "<img src=x onerror=alert(1)>"
        r = add(c, body(title=mark, settings={"lines": [line(TH, "humidity", label=mark)]}))
        assert r.status_code == 201, r.text
        p = panel(c, r.json()["id"])
        assert p["title"] == mark and p["settings"]["lines"][0]["label"] == mark
        designate(c, PLUG, {**HEATER, "name": mark})
        assert chart(c)["shade"][0]["name"] == mark


@pytest.mark.parametrize(
    ("b", "field"),
    [
        (body(title=""), "title"),
        (body(title="x" * 61), "title"),
        (body(title="Pu\x00mp"), "title"),
        (body(location_id="shed"), "location_id"),
        (body(kind="gauge"), "kind"),
        (body(kind="cycles"), "kind"),
        (body(settings={"lines": []}), "settings.lines"),
        (body(settings={"lines": [line(TH, "humidity")] * 17}), "settings.lines"),
        (body(settings={"lines": [line(TH, "humidity")] * 2}), "settings.lines.1"),
        (body(settings={"lines": [line("greenhouse_th")]}), "settings.lines.0.device"),
        (body(settings={"lines": [line(NOBODY)]}), "settings.lines.0.device"),
        (body(settings={"lines": [line(TH, "nope")]}), "settings.lines.0.property"),
        (body(settings={"lines": [line(PLUG, "state")]}), "settings.lines.0.property"),
        (
            body(
                settings={"lines": [line(TH, "humidity"), line(TH, "voltage"), line(PLUG, "power")]}
            ),
            "settings.lines.2",
        ),
        (body(settings={"lines": [line(TH, "humidity", label="")]}), "settings.lines.0.label"),
        (
            body(settings={"lines": [line(TH, "humidity", label="x" * 61)]}),
            "settings.lines.0.label",
        ),
        (body(settings={"lines": [line(TH, "humidity", label="a\x07")]}), "settings.lines.0.label"),
        (body(settings={"lines": [line(TH, "humidity", x=1)]}), "settings.lines.0.x"),
        (body(settings={"shade": [PLUG, PLUG]}), "settings.shade.1"),
        (body(settings={"shade": [PLUG] * 9}), "settings.shade"),
        (body(settings={"shade": [OUTDOOR]}), "settings.shade.0"),
        (body(settings={"shade": [NOBODY]}), "settings.shade.0"),
        (body(settings={"shade": ["greenhouse_plug"]}), "settings.shade.0"),
        (body(extra=1), "extra"),
        (body(settings={"extra": 1}), "settings.extra"),
        ({k: v for k, v in body().items() if k != "settings"}, "settings"),
    ],
)
def test_write_refusals(settings: Settings, b: dict[str, Any], field: str) -> None:
    # The field itself, not one inside it: 17 copies of a line are refused for their number,
    # not as a repeat at settings.lines.1.
    def names_field(r: Any) -> bool:
        n = named(r)
        return n == field or n.startswith((f"{field}:", f"{field} "))

    with stack(settings) as c:
        switch(c)
        r = add(c, b)
        assert r.status_code == 422, r.text
        assert names_field(r), r.text
        if field != "kind":
            pb = {k: v for k, v in b.items() if k != "kind"}
            r = put(c, "temps", pb)
            assert r.status_code == 422, r.text
            assert names_field(r), r.text
        assert ids(c) == ["temps"]
        assert panel(c, "temps")["settings"] == SETTINGS_OUT


def test_shade_may_be_left_out(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        b = body()
        del b["settings"]["shade"]
        r = add(c, b)
        assert r.status_code == 201, r.text
        assert r.json()["settings"]["shade"] == []
        r = put(c, "temps", put_body() | {"settings": {"lines": [line(TH, "humidity")]}})
        assert r.status_code == 200, r.text
        assert r.json()["settings"]["shade"] == []


@pytest.mark.parametrize("ref", ["line", "shade"])
def test_hidden_and_outside_devices_are_refused(settings: Settings, ref: str) -> None:
    with stack(settings) as c:
        switch(c)

        def attempt(dev: str) -> Any:
            if ref == "line":
                return add(c, body(settings={"lines": [line(dev)]}))
            return add(c, body(settings={"shade": [dev]}))

        field = "settings.lines.0.device" if ref == "line" else "settings.shade.0"
        target = TH if ref == "line" else PLUG
        hide(c, target)
        r = attempt(target)
        assert r.status_code == 422 and named(r).startswith(field), r.text
        hide(c, target, False)
        assert attempt(target).status_code == 201
        report(c, "bench:stray", {"temperature": 20}, at=NOW, name="stray")
        stray = svc(c).registry.get("stray").id
        r = attempt(stray)
        assert r.status_code == 422 and named(r).startswith(field), r.text


def test_at_most_20_panels_in_a_location(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for i in range(19):
            assert add(c, body(title=f"P{i}")).status_code == 201
        r = add(c, body(title="One too many"))
        assert r.status_code == 422 and named(r).startswith("location_id") and "20" in r.text


@pytest.mark.parametrize("pids", [["temps", "temps"], [], ["temps", "nope"], ["nope"]])
def test_order_must_list_every_panel_of_the_location_once(
    settings: Settings, pids: list[str]
) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, body())
        r = order(c, "greenhouse", pids)
        assert r.status_code == 422 and named(r).startswith("ids"), r.text
        assert ids(c, location="greenhouse") == ["temps", "humidity"]


# ---------------------------------------------------------------- designations (criterion 2)
def stored_designation_is_null(settings: Settings, device_id: str) -> bool:
    """Whether the row's designation is SQL NULL, as migration 0007 leaves it, not JSON null."""

    async def go() -> bool:
        eng = create_async_engine(settings.database_url)
        async with eng.connect() as conn:
            q = sa.text("SELECT designation IS NULL FROM device_settings WHERE device_id = :d")
            got = (await conn.execute(q, {"d": device_id})).scalar_one()
        await eng.dispose()
        return bool(got)

    return asyncio.run(go())


def test_designation_set_replace_remove(settings: Settings) -> None:
    with stack(settings) as c:
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] == {**HEATER, "above": 50.0}
        assert c.get(f"/api/v1/devices/{TH}").json()["designation"] is None
        switch(c)
        r = patch(c, PLUG, {"designation": {**HEATER, "name": "  Pump ", "above": 5}})
        assert r.status_code == 200, r.text
        assert r.json()["designation"] == {**HEATER, "name": "Pump", "above": 5.0}
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"]["name"] == "Pump"
        assert chart(c)["shade"][0]["name"] == "Pump"
        r = patch(c, PLUG, {"hidden": False})  # omitted designation is left as is
        assert r.json()["designation"]["name"] == "Pump"
        r = patch(c, PLUG, {"designation": None})
        assert r.status_code == 200 and r.json()["designation"] is None
        assert chart(c)["shade"] == []
        assert stored_designation_is_null(settings, PLUG)
        state = {"kind": "powered_appliance", "name": "Plug", "property": "state", "above": 0}
        assert patch(c, PLUG, {"designation": state}).status_code == 200


def test_a_hidden_device_keeps_its_designation(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        hide(c, PLUG)
        hide(c, PLUG, False)
        assert chart(c)["shade"][0]["name"] == "Heater"


@pytest.mark.parametrize(
    ("d", "field"),
    [
        ({**HEATER, "kind": "thermostat"}, "designation"),
        ({**HEATER, "extra": 1}, "designation"),
        ({**HEATER, "property": "nope"}, "designation.property"),
        ({**HEATER, "property": "power_on_behavior"}, "designation.property"),
        ({**HEATER, "name": ""}, "designation.name"),
        ({**HEATER, "name": "x" * 61}, "designation.name"),
        ({**HEATER, "name": "a\x00"}, "designation.name"),
        ({**HEATER, "above": "inf"}, "designation.above"),
        ({**HEATER, "above": "nan"}, "designation.above"),
    ],
)
def test_designation_refusals(settings: Settings, d: dict[str, Any], field: str) -> None:
    with stack(settings) as c:
        switch(c)
        r = patch(c, PLUG, {"designation": d})
        assert r.status_code == 422, r.text
        assert named(r).startswith(field), r.text
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] == {**HEATER, "above": 50.0}


def test_designation_auth(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        b = {"designation": None}
        assert patch(c, PLUG, b, headers={**H, "X-Test-User": ""}).status_code == 401
        assert patch(c, PLUG, b, headers=VIEWER).status_code == 403
        assert patch(c, PLUG, b, headers=OPERATOR).status_code == 403
        assert c.patch(f"/api/v1/devices/{PLUG}/settings", json=b).status_code == 403
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] is not None


# ---------------------------------------------------------------- switch (criterion 8)
def test_switch_copies_designations_and_panels(settings: Settings) -> None:
    cfg = config(
        [
            temps(title="  Temps "),
            temps(
                id="ghost",
                settings={"lines": [line("old_th")], "shade": []},
            ),
            temps(
                id="part",
                settings={"lines": [line("old_th"), line("greenhouse_th")], "shade": ["old_plug"]},
            ),
            temps(id="hidden", settings={"lines": [line("outdoor_th")], "shade": [PLUG]}),
            temps(id="bare", settings={"lines": [line(TH)], "shade": ["outdoor_th"]}),
        ],
        devices={"outdoor_th": {"location": "porch", "hidden": True}},
    )
    with stack(settings, cfg) as c:
        expected = {
            "devices": 3,  # with greenhouse_th, for its label
            "panels": 4,
            "unresolved": ["panels.ghost.settings.lines"],
            "unresolved_optional": [
                "panels.ghost.settings.lines.0.device",
                "panels.part.settings.lines.0.device",
                "panels.part.settings.shade.0",
            ],
            "invalid": [],
        }
        assert preview(c).json() == expected
        r = switch(c)
        assert r.status_code == 200, r.text
        assert r.json() == expected
        assert ids(c) == ["temps", "part", "hidden", "bare"]
        p = panel(c, "temps")
        assert p["title"] == "Temps"
        assert lines_of(p) == [(TH, "temperature", True), (OUTDOOR, "temperature", False)]
        assert lines_of(panel(c, "part")) == [(TH, "temperature", True)]
        assert panel(c, "part")["settings"]["shade"] == []
        assert lines_of(panel(c, "hidden")) == [(OUTDOOR, "temperature", False)]
        assert shade_of(panel(c, "bare")) == [(OUTDOOR, False)]  # copied, undesignated
        hide(c, OUTDOOR, False)
        assert lines_of(panel(c, "hidden")) == [(OUTDOOR, "temperature", True)]
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"]["name"] == "Heater"
        (row,) = audits(c, "device_settings.import")
        assert row["detail"] == expected


@pytest.mark.parametrize(
    ("p", "devices", "path"),
    [
        (
            temps(settings={"lines": [line("greenhouse_th", "nope")]}),
            None,
            "panels.temps.settings.lines.0.property",
        ),
        (
            temps(settings={"lines": [line("greenhouse_plug", "state")]}),
            None,
            "panels.temps.settings.lines.0.property",
        ),
        (
            temps(settings={"lines": [line("greenhouse_th"), line(TH)]}),
            None,
            "panels.temps.settings.lines.1",
        ),
        (
            temps(settings={"shade": ["greenhouse_plug", PLUG]}),
            None,
            "panels.temps.settings.shade.1",
        ),
        (
            temps(
                settings={
                    "lines": [
                        line("greenhouse_th"),
                        line("greenhouse_th", "humidity"),
                        line("greenhouse_plug", "power"),
                    ]
                }
            ),
            None,
            "panels.temps.settings.lines.2",
        ),
        (temps(title="Te\x07mps"), None, "panels.temps.title"),
        (
            temps(),
            {
                "greenhouse_plug": {
                    "location": "greenhouse",
                    "designation": {**HEATER, "property": "pwer"},
                }
            },
            "devices.greenhouse_plug.designation.property",
        ),
    ],
)
def test_switch_refuses_invalid_config(
    settings: Settings, p: dict[str, Any], devices: dict[str, Any] | None, path: str
) -> None:
    with stack(settings, config([p], devices=devices)) as c:
        body_ = preview(c).json()
        assert [x.split(":")[0] for x in body_["invalid"]] == [path]
        r = switch(c)
        assert r.status_code == 422
        assert r.json()["invalid"] == body_["invalid"]
        assert c.get("/api/v1/site").json()["device_settings_source"] == "config"
        assert audits(c, "device_settings.import") == []


def test_switch_names_a_property_it_refuses_once(settings: Settings) -> None:
    p = temps(settings={"lines": [line("greenhouse_th", "nope")]})
    designation = {**HEATER, "property": "pwer"}
    devices = {"greenhouse_plug": {"location": "greenhouse", "designation": designation}}
    with stack(settings, config([p], devices=devices)) as c:
        assert sorted(preview(c).json()["invalid"]) == [
            "devices.greenhouse_plug.designation.property: 'pwer' is not a numeric or binary"
            " property of the device",
            "panels.temps.settings.lines.0.property: 'nope' is not a numeric property of the"
            " device",
        ]


def test_switch_refuses_more_than_20_panels_in_a_location(settings: Settings) -> None:
    many = [temps(id=f"p{i}", title=f"P{i}") for i in range(21)]
    with stack(settings, config([*many, temps(id="porch", location="porch")])) as c:
        invalid = [x.split(":")[0] for x in preview(c).json()["invalid"]]
        assert invalid == [f"panels.p{i}.location" for i in range(21)]
        assert switch(c).status_code == 422


def test_switch_is_one_transaction(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    with stack(settings) as c:
        storage = svc(c).storage

        async def fail(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("database gone")

        monkeypatch.setattr(storage, "_replace_panels", fail)
        with pytest.raises(RuntimeError):
            c.portal.call(svc(c).device_settings_admin.import_, "admin@example.com")  # type: ignore[union-attr]
        monkeypatch.undo()
        assert c.portal.call(storage.load_device_settings) == []  # type: ignore[union-attr]
        assert c.portal.call(storage.load_panels) == []  # type: ignore[union-attr]
        assert not c.portal.call(storage.device_settings_in_database)  # type: ignore[union-attr]
        assert c.get("/api/v1/site").json()["device_settings_source"] == "config"


# ---------------------------------------------------------------- location delete, unplaced
def test_location_delete_is_refused_while_panels_name_it(settings: Settings) -> None:
    with stack(settings, config([temps(location="porch")])) as c:
        switch_locations(c)
        r = c.delete("/api/v1/locations/porch", headers=H)
        assert r.status_code == 409
        assert r.json()["detail"] == "config/sensable.yaml panels name this location: temps"


def test_unplaced_panel_can_be_moved_or_removed(settings: Settings) -> None:
    with stack(settings, config([temps(location="shed"), temps(id="barn", location="barn")])) as c:
        switch(c)
        assert [p["placed"] for p in listing(c)] == [False, False]
        r = put(c, "temps", put_body(title="Temps", location_id="greenhouse"))
        assert r.status_code == 200 and r.json()["placed"] is True
        assert delete(c, "barn").status_code == 204
        assert ids(c) == ["temps"]


# ---------------------------------------------------------------- refusals
def test_order_refuses_unknown_fields(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        url = "/api/v1/locations/greenhouse/panel-order"
        r = c.put(url, json={"ids": ["temps"], "extra": 1}, headers=H)
        assert r.status_code == 422 and named(r) == "extra"


def routes() -> list[tuple[str, str, dict[str, Any] | None, bool]]:
    """(method, url, body, admin only)."""
    return [
        ("GET", "/api/v1/panels", None, False),
        ("GET", "/api/v1/panels/temps", None, False),
        ("GET", "/api/v1/panels/temps/chart", None, False),
        ("POST", "/api/v1/panels", body(), True),
        ("PUT", "/api/v1/panels/temps", put_body(), True),
        ("DELETE", "/api/v1/panels/temps", None, True),
        ("PUT", "/api/v1/locations/greenhouse/panel-order", {"ids": ["temps"]}, True),
    ]


def test_no_identity_is_401(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, b, _ in routes():
            r = c.request(method, url, json=b, headers={**H, "X-Test-User": ""})
            assert r.status_code == 401, (method, url, r.status_code)
        assert ids(c) == ["temps"]


def test_unlisted_user_is_403(settings: Settings) -> None:
    with stack(settings) as c:
        for method, url, b, _ in routes():
            r = c.request(method, url, json=b, headers={**H, "X-Test-User": "nobody@example.com"})
            assert r.status_code == 403, (method, url, r.status_code)


@pytest.mark.parametrize("who", [VIEWER, OPERATOR])
def test_admin_routes_refuse_viewers_and_operators(settings: Settings, who: dict[str, str]) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, b, admin in routes():
            r = c.request(method, url, json=b, headers=who)
            assert r.status_code == (403 if admin else 200), (method, url, r.status_code)
        assert ids(c) == ["temps"]


def test_writes_need_the_csrf_header(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, b, _ in routes():
            if method == "GET":
                continue
            r = c.request(method, url, json=b)
            assert r.status_code == 403, (method, url, r.status_code)
        assert panel(c, "temps")["settings"] == SETTINGS_OUT


# ---------------------------------------------------------------- removed (criterion 11)
def test_cycles_routes_and_summaries_are_removed(settings: Settings) -> None:
    with stack(settings) as c:
        for tail in ("summary", "cycles", "cycles/daily"):
            r = c.get(f"/api/v1/panels/temps/{tail}")
            assert r.status_code == 404 and r.json()["detail"] == "Not Found", tail
        schemas = c.get("/api/v1/openapi.json").json()["components"]["schemas"]
        assert not [s for s in schemas if "Cycles" in s]


# ---------------------------------------------------------------- line colors (chart-line-colors.md)
def stored_lines(c: TestClient, pid: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        rows = await svc(c).storage.load_panels()
        return list(next(r for r in rows if r["id"] == pid)["settings"]["lines"])

    return c.portal.call(go)  # type: ignore[union-attr]


def colors_of(lines: list[dict[str, Any]]) -> list[Any]:
    return [x["color"] for x in lines]


def test_line_colors_are_stored_and_answered(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        b = body(settings={"lines": [line(TH, "humidity", color=6), line(OUTDOOR)]})
        r = add(c, b)
        assert r.status_code == 201, r.text
        pid = r.json()["id"]
        assert colors_of(panel(c, pid)["settings"]["lines"]) == [6, None]
        assert colors_of(chart(c, pid)["lines"]) == [6, None]
        stored = stored_lines(c, pid)
        assert stored[0]["color"] == 6
        assert "color" not in stored[1] and stored[1]["label"] is None
    with stack(settings) as c:
        assert colors_of(panel(c, pid)["settings"]["lines"]) == [6, None]


@pytest.mark.parametrize("bad", [0, 9, True, "2", 2.0, 1.5])
def test_line_color_refused(settings: Settings, bad: Any) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, body(settings={"lines": [line(TH, "humidity", color=bad)]}))
        assert r.status_code == 422 and named(r) == "settings.lines.0.color", r.text
        assert "extra_forbidden" not in r.text
        hide(c, TH)  # the panel's greenhouse_th line is now held by the carve-out
        held = {"lines": [line(TH, color=bad), line(OUTDOOR, label="Outdoors")]}
        r = put(c, "temps", put_body(settings=held))
        assert r.status_code == 422 and named(r) == "settings.lines.0.color", r.text
        assert "extra_forbidden" not in r.text
        assert colors_of(panel(c, "temps")["settings"]["lines"]) == [None, None]
        assert len(ids(c)) == 1


@pytest.mark.parametrize("ok", [1, 8])
def test_line_color_bounds_accepted(settings: Settings, ok: int) -> None:
    with stack(settings) as c:
        switch(c)
        hide(c, TH)
        held = {"lines": [line(TH, color=ok), line(OUTDOOR, label="Outdoors")]}
        r = put(c, "temps", put_body(settings=held))
        assert r.status_code == 200, r.text
        assert colors_of(panel(c, "temps")["settings"]["lines"]) == [ok, None]


def test_switch_copies_a_file_line_color(settings: Settings) -> None:
    cfg = config(panels=[temps(settings={"lines": [line("greenhouse_th", color=3)]})])
    with stack(settings, cfg) as c:
        switch(c)
        assert colors_of(panel(c, "temps")["settings"]["lines"]) == [3]


@pytest.mark.parametrize("bad", [0, 9, "2", 2.0, True])
def test_a_bad_file_line_color_fails_the_load(bad: Any) -> None:
    with pytest.raises(ValidationError, match="color") as e:
        config(panels=[temps(settings={"lines": [line("greenhouse_th", color=bad)]})])
    assert "Extra inputs" not in str(e.value)


def test_the_config_schema_bounds_a_line_color() -> None:
    import jsonschema

    schema = json.loads((REPO / "config" / "sensable.schema.json").read_text())

    def site(color: Any) -> dict[str, Any]:
        lines = [{"device": "greenhouse_th", "property": "temperature", "color": color}]
        return {
            "site": {"name": "x", "timezone": "UTC"},
            "panels": [{**TEMPS, "settings": {"lines": lines}}],
        }

    for ok in (1, 8):
        jsonschema.validate(site(ok), schema)
    for bad in (0, 9, "2"):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(site(bad), schema)
