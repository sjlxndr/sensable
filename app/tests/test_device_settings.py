# SPDX-License-Identifier: Apache-2.0
"""Per-device settings managed from the UI (docs/specs/device-settings.md)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.storage.tables import alert_events, audit_log, device_settings, kv
from sensable.transports.zigbee2mqtt.catalog import zigbee_id

from .conftest import HeaderVerifier, bridge_devices, feed, site_config
from .kinds import PROBE, PROBE_TYPE

H = {"X-Requested-With": "sensable"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
OPERATOR = {**H, "X-Test-User": "op@example.com"}
TH = "zigbee:0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "zigbee:0xa4c1380000000002"  # outdoor_th
PLUG = "zigbee:0x282c020000000003"  # greenhouse_plug
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)

KINDS = [PROBE]
TYPES = [PROBE_TYPE]
HEATER = {
    "kind": "probe",
    "id": "heater",
    "location": "greenhouse",
    "title": "Heater",
    "settings": {
        "lines": [
            {"device": "greenhouse_th", "property": "temperature"},
            {"device": "outdoor_th", "property": "temperature"},
        ],
    },
}


def config(**devices: dict[str, Any]) -> SiteConfig:
    base: dict[str, dict[str, Any]] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        "greenhouse_plug": {"location": "greenhouse"},
    }
    base.update(devices)
    return site_config(kinds=KINDS, types=TYPES, devices=base, panels=[HEATER])


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(
        settings,
        cfg or config(),
        kinds=KINDS,
        types=TYPES,
        verifier=HeaderVerifier(),
        background=False,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        yield c


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def site(c: TestClient) -> dict[str, Any]:
    r = c.get("/api/v1/site")
    assert r.status_code == 200, r.text
    return r.json()


def device(c: TestClient, dev: str) -> dict[str, Any]:
    r = c.get(f"/api/v1/devices/{dev}")
    assert r.status_code == 200, r.text
    return r.json()


def listed(c: TestClient) -> list[str]:
    return [d["id"] for d in c.get("/api/v1/devices").json()["items"]]


def preview(c: TestClient) -> Any:
    return c.get("/api/v1/device-settings/import")


def switch(c: TestClient) -> Any:
    return c.post("/api/v1/device-settings/import", headers=H)


def patch(c: TestClient, dev: str, body: dict[str, Any], headers: dict[str, str] = H) -> Any:
    return c.patch(f"/api/v1/devices/{dev}/settings", json=body, headers=headers)


def compare(c: TestClient) -> Any:
    """The panel's outdoor line as an admin reads it."""
    return c.get("/api/v1/panels/heater").json()["settings"]["lines"][1]


def audits(c: TestClient, action: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            q = select(audit_log).where(audit_log.c.action == action).order_by(audit_log.c.id)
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


def alert_state(c: TestClient, rule: str, dev: str) -> str | None:
    st = svc(c).alerts.states.get(f"{rule}|{dev}")
    return st.state if st else None


def handle(c: TestClient, topic: str, payload: str, at: datetime) -> None:
    c.portal.call(svc(c).transports.handle, topic, payload.encode(), at)  # type: ignore[union-attr]


# ---------------------------------------------------------------- source and shown settings
def test_config_mode_by_default(settings: Settings) -> None:
    cfg = config(greenhouse_th={"label": "Greenhouse sensor", "stale_after": "30m"})
    with stack(settings, cfg) as c:
        s = site(c)
        assert s["device_settings_source"] == "config"
        assert s["stale_after_default"] == "2h"
        assert device(c, TH)["stale_after"] == "30m"
        assert device(c, PLUG)["stale_after"] is None


def test_site_default_is_null_when_unset(settings: Settings) -> None:
    cfg = site_config(alerts={"defaults": {"stale_after": None}})
    with stack(settings, cfg) as c:
        assert site(c)["stale_after_default"] is None


def test_config_mode_hides_as_today(settings: Settings) -> None:
    with stack(settings, config(outdoor_th={"hidden": True})) as c:
        assert OUTDOOR not in listed(c)
        assert c.get(f"/api/v1/devices/{OUTDOOR}").status_code == 404
        hidden = c.get("/api/v1/device-settings/hidden").json()
        assert [d["id"] for d in hidden] == [OUTDOOR]


# ---------------------------------------------------------------- switch
def test_preview_writes_nothing_then_switch_copies(settings: Settings) -> None:
    cfg = config(
        greenhouse_th={"label": "Greenhouse sensor", "stale_after": "30m"},
        old_plug={"hidden": True},
        **{PLUG: {"stale_after": "1h"}},  # the ID key wins over the friendly-name key
    )
    with stack(settings, cfg) as c:
        r = preview(c)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body == {
            "devices": 3,  # greenhouse_th, outdoor_th for its label, and the plug by its ID
            "panels": 1,
            "unresolved": ["devices.old_plug"],
            "unresolved_optional": [],
            "invalid": [],
        }
        assert site(c)["device_settings_source"] == "config"
        r = switch(c)
        assert r.status_code == 200, r.text
        assert r.json() == body
        assert site(c)["device_settings_source"] == "database"
        assert device(c, TH)["stale_after"] == "30m"
        assert device(c, PLUG)["stale_after"] == "1h"
        assert compare(c) == {"device": OUTDOOR, "property": "temperature", "available": True}


@pytest.mark.parametrize(
    ("entry", "path"),
    [
        ({"stale_after": "30s"}, "stale_after"),
        ({"stale_after": "400d"}, "stale_after"),
        ({"stale_after": "90.5s"}, "stale_after"),
    ],
)
def test_switch_refuses_invalid_config(
    settings: Settings, entry: dict[str, Any], path: str
) -> None:
    with stack(settings, config(greenhouse_plug=entry)) as c:
        body = preview(c).json()
        assert [x.split(":")[0] for x in body["invalid"]] == [f"devices.greenhouse_plug.{path}"]
        r = switch(c)
        assert r.status_code == 422
        assert r.json()["invalid"] == body["invalid"]
        assert site(c)["device_settings_source"] == "config"
        assert audits(c, "device_settings.import") == []


def test_switch_is_one_way(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert switch(c).status_code == 409
        assert preview(c).status_code == 409


def test_concurrent_switches_take_one_lock(settings: Settings) -> None:
    with stack(settings) as c:

        async def both() -> list[Any]:
            ds = svc(c).device_settings_admin
            return await asyncio.gather(
                ds.import_("admin@example.com"),
                ds.import_("admin@example.com"),
                return_exceptions=True,
            )

        results = c.portal.call(both)  # type: ignore[union-attr]
        assert sum(isinstance(r, dict) for r in results) == 1
        assert sum(getattr(r, "status", None) == 409 for r in results) == 1


def test_settings_survive_a_restart_and_ignored_config_is_logged(
    settings: Settings, caplog: Any
) -> None:
    cfg = config(outdoor_th={"stale_after": "30m"})
    with stack(settings, cfg) as c:
        switch(c)
        patch(c, TH, {"stale_after": "45m"})
    caplog.clear()
    with caplog.at_level(logging.WARNING), stack(settings, cfg) as c:
        assert site(c)["device_settings_source"] == "database"
        assert device(c, TH)["stale_after"] == "45m"
        assert device(c, OUTDOOR)["stale_after"] == "30m"
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("0 hidden" in m and "1 stale_after" in m for m in msgs), msgs


# ---------------------------------------------------------------- settings
def test_writes_are_refused_in_config_mode(settings: Settings) -> None:
    with stack(settings) as c:
        r = patch(c, TH, {"hidden": True})
        assert r.status_code == 409 and "import" in r.json()["detail"]
        assert TH in listed(c)


def test_hide_and_unhide(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = patch(c, OUTDOOR, {"hidden": True})
        assert r.status_code == 200, r.text
        assert r.json() == {
            "hidden": True,
            "stale_after": None,
            "designation": None,
            "card_properties": None,
            "label": "Outdoor",
        }
        assert OUTDOOR not in listed(c)
        assert c.get(f"/api/v1/devices/{OUTDOOR}").status_code == 404
        assert [d["id"] for d in c.get("/api/v1/device-settings/hidden").json()] == [OUTDOOR]
        assert compare(c)["available"] is False  # its device is hidden
        assert patch(c, OUTDOOR, {"hidden": False}).status_code == 200
        assert OUTDOOR in listed(c)
        assert compare(c) == {"device": OUTDOOR, "property": "temperature", "available": True}


@pytest.mark.parametrize(
    ("value", "shown"),
    [("45m", "45m"), ("1.5h", "90m"), (3600, "1h"), ("365d", "365d"), ("1m", "1m")],
)
def test_stale_after_forms(settings: Settings, value: Any, shown: str) -> None:
    with stack(settings) as c:
        switch(c)
        r = patch(c, TH, {"stale_after": value})
        assert r.status_code == 200, r.text
        assert r.json()["stale_after"] == device(c, TH)["stale_after"] == shown
        assert patch(c, TH, {"stale_after": None}).json()["stale_after"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"hidden": None},
        {"stale_after": "59s"},
        {"stale_after": "366d"},
        {"stale_after": 90.5},
        {"stale_after": "90"},
        {"stale_after": "soon"},
        {"hidden": True, "extra": 1},
    ],
)
def test_settings_refusals(settings: Settings, body: dict[str, Any]) -> None:
    with stack(settings) as c:
        switch(c)
        assert patch(c, TH, body).status_code == 422
        assert device(c, TH)["stale_after"] is None and TH in listed(c)


def test_stale_after_is_used_by_tick(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        handle(c, "zigbee2mqtt/greenhouse_th", '{"temperature": 20}', T0)
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=5))  # type: ignore[union-attr]
        assert alert_state(c, "stale", TH) in (None, "ok")  # the 2h default
        patch(c, TH, {"stale_after": "2m"})
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=5))  # type: ignore[union-attr]
        assert alert_state(c, "stale", TH) == "firing"


def test_a_device_outside_the_device_list_is_unresolved(settings: Settings) -> None:
    with stack(settings, config(stray={"hidden": True})) as c:
        handle(c, "zigbee2mqtt/stray", '{"temperature": 20}', T0)
        assert "devices.stray" in preview(c).json()["unresolved"]
        switch(c)
        stray = svc(c).registry.get("stray")
        assert not svc(c).device_settings.hidden(stray)


def test_a_failed_commit_leaves_the_settings_as_they_were(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with stack(settings) as c:
        switch(c)
        patch(c, TH, {"stale_after": "1h"})

        async def fail(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("database gone")

        storage = svc(c).storage
        real = storage.save_device_settings
        monkeypatch.setattr(storage, "save_device_settings", fail)
        admin = svc(c).device_settings_admin
        dev = svc(c).registry.by_id[TH]
        with pytest.raises(RuntimeError):
            c.portal.call(admin.update_settings, "admin@example.com", dev, {"stale_after": "2h"})  # type: ignore[union-attr]
        assert device(c, TH)["stale_after"] == "1h"
        monkeypatch.setattr(storage, "save_device_settings", real)
        assert patch(c, TH, {"stale_after": "3h"}).status_code == 200  # the lock was released


# ---------------------------------------------------------------- refusals
def routes(dev: str) -> list[tuple[str, str, dict[str, Any] | None]]:
    return [
        ("GET", "/api/v1/device-settings/import", None),
        ("POST", "/api/v1/device-settings/import", None),
        ("GET", "/api/v1/device-settings/hidden", None),
        ("PATCH", f"/api/v1/devices/{dev}/settings", {"hidden": True}),
    ]


@pytest.mark.parametrize("who", [VIEWER, OPERATOR])
def test_admin_only(settings: Settings, who: dict[str, str]) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, body in routes(PLUG):
            r = c.request(method, url, json=body, headers=who)
            assert r.status_code == 403, (method, url, r.status_code)


def test_writes_need_the_csrf_header(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        assert patch(c, TH, {"stale_after": "1h"}).status_code == 200  # with the header
        for method, url, body in routes(PLUG):
            if method == "GET":
                continue
            r = c.request(method, url, json=body)
            assert r.status_code == 403, (method, url, r.status_code)
        assert PLUG in listed(c)


def test_unknown_hidden_and_outside_devices(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, body in routes("0xffffffffffffffff")[3:]:
            assert c.request(method, url, json=body, headers=H).status_code == 404
        assert patch(c, PLUG, {"hidden": True}).status_code == 200  # works on a hidden device
        assert patch(c, PLUG, {"hidden": False}).status_code == 200
        # A device seen on MQTT but not in Zigbee2MQTT's device list.
        handle(c, "zigbee2mqtt/stray", '{"temperature": 20}', T0)
        stray = svc(c).registry.get("stray").id
        for method, url, body in routes(stray)[3:]:
            r = c.request(method, url, json=body, headers=H)
            assert r.status_code == 409, (method, url, r.status_code)


# ---------------------------------------------------------------- effect
def test_hiding_resolves_its_alerts(settings: Settings) -> None:
    built_in = ["offline", "stale", "battery-low"]
    with stack(settings) as c:
        switch(c)
        tick = svc(c).alerts.tick
        handle(c, "zigbee2mqtt/greenhouse_th", '{"temperature": 3, "battery": 5}', T0)
        c.portal.call(tick, T0 + timedelta(minutes=11))  # type: ignore[union-attr]
        c.portal.call(tick, T0 + timedelta(hours=3))  # type: ignore[union-attr]
        handle(c, "zigbee2mqtt/greenhouse_th/availability", '{"state": "offline"}', T0)
        for rule in ["greenhouse-too-cold", *built_in]:
            assert alert_state(c, rule, TH) == "firing", rule
        patch(c, TH, {"hidden": True})
        for rule in ["greenhouse-too-cold", *built_in]:
            assert alert_state(c, rule, TH) == "ok", rule
        assert [a for a in svc(c).alerts.active() if a["device_id"] == TH] == []
        patch(c, TH, {"hidden": False})
        later = T0 + timedelta(hours=4)
        handle(c, "zigbee2mqtt/greenhouse_th", '{"temperature": 3}', later)
        c.portal.call(tick, later + timedelta(minutes=11))  # type: ignore[union-attr]
        assert alert_state(c, "greenhouse-too-cold", TH) == "firing"  # evaluated again


def test_each_change_publishes_site(settings: Settings) -> None:
    with stack(settings) as c:
        seen = capture_bus(c)
        switch(c)
        patch(c, TH, {"stale_after": "1h"})
        patch(c, TH, {"stale_after": "1s"})  # refused: no event
        assert seen.count("site") == 2


def test_changes_are_audited(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        patch(c, TH, {"hidden": True})
        imp = audits(c, "device_settings.import")
        assert len(imp) == 1 and imp[0]["target"] is None and imp[0]["detail"]["panels"] == 1
        (row,) = audits(c, "device.settings")
        assert (row["actor"], row["target"], row["detail"]) == (
            "admin@example.com",
            TH,
            {"hidden": True},
        )


# ---------------------------------------------------------------- rename
def test_a_panel_line_survives_a_rename_and_name_refs_follow_the_mode(settings: Settings) -> None:
    with stack(settings) as c:
        refs = c.get(f"/api/v1/devices/{OUTDOOR}/name").json()["name_refs"]
        assert "panels.heater.settings.lines.1.device" in refs
        assert "devices.outdoor_th" in refs  # label and location
        switch(c)
        refs = c.get(f"/api/v1/devices/{OUTDOOR}/name").json()["name_refs"]
        assert not any(r.startswith("panels.") for r in refs)
        assert "devices.outdoor_th" in refs  # its label still comes from the file
        renamed = [
            {**d, "friendly_name": "porch_th"} if zigbee_id(d.get("ieee_address")) == OUTDOOR else d
            for d in bridge_devices()
        ]
        feed(c, "zigbee2mqtt/bridge/devices", renamed)
        assert compare(c) == {"device": OUTDOOR, "property": "temperature", "available": True}


# ---------------------------------------------------------------- the card (card-properties.md)
def plug_with(*extra: dict[str, Any], without: str | None = None) -> list[dict[str, Any]]:
    """The bridge's devices, the plug exposing ``extra`` and not ``without``."""
    out = bridge_devices()
    for d in out:
        if zigbee_id(d.get("ieee_address")) == PLUG:
            exposes = d["definition"]["exposes"]
            if without:
                exposes = [
                    e
                    for e in exposes
                    if e.get("property") != without
                    and not any(f.get("property") == without for f in e.get("features", []))
                ]
            d["definition"]["exposes"] = [*exposes, *extra]
    return out


NOTE = {"type": "text", "name": "note", "property": "note", "access": 7}
IDENTIFY = {"type": "numeric", "name": "identify", "property": "identify", "access": 2}


def card(c: TestClient, body: Any, dev: str = PLUG, headers: dict[str, str] = H) -> Any:
    return patch(c, dev, {"card_properties": body}, headers)


def reason(r: Any) -> str:
    return str(r.json())


def test_card_properties_are_stored_answered_and_audited(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert device(c, PLUG)["card_properties"] is None
        seen = capture_bus(c)
        r = card(c, ["energy", "power"])
        assert r.status_code == 200, r.text
        assert r.json()["card_properties"] == ["energy", "power"]
        assert seen.count("site") == 1
        assert device(c, PLUG)["card_properties"] == ["energy", "power"]
        items = {d["id"]: d for d in c.get("/api/v1/devices").json()["items"]}
        assert items[PLUG]["card_properties"] == ["energy", "power"]
        assert items[TH]["card_properties"] is None
        assert card(c, None).json()["card_properties"] is None
        assert [a["detail"] for a in audits(c, "device.settings")] == [
            {"card_properties": ["energy", "power"]},
            {"card_properties": None},
        ]
        assert card(c, ["state"]).status_code == 200
    with stack(settings) as c:
        assert device(c, PLUG)["card_properties"] == ["state"]


def test_card_accepts_diagnostic_config_and_derived_properties(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert card(c, ["state", "power", "led_brightness", "voltage"]).status_code == 200
        assert card(c, ["battery", "temperature_units"], TH).status_code == 200
        derived = [p["property"] for p in device(c, TH)["properties"] if p.get("derived")]
        assert "dew_point" in derived
        assert card(c, ["dew_point"], TH).status_code == 200


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (["state", "power", "energy", "current", "voltage"], "card_properties"),
        ([], "card_properties"),
        (["power", "power"], "card_properties"),
        ([5], "card_properties"),
        ("power", "card_properties"),
    ],
)
def test_card_shape_is_422(settings: Settings, body: Any, why: str) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        r = card(c, body)
        assert r.status_code == 422, r.text
        assert why in reason(r) and "extra" not in reason(r).lower()
        assert device(c, PLUG)["card_properties"] is None
        assert audits(c, "device.settings") == []


@pytest.mark.parametrize("name", ["note", "identify", "nothing_like_it"])
def test_card_refuses_a_property_that_is_not_eligible(settings: Settings, name: str) -> None:
    with stack(settings) as c:
        feed(c, "zigbee2mqtt/bridge/devices", plug_with(NOTE, IDENTIFY))
        assert switch(c).status_code == 200
        r = card(c, ["power", name])
        assert r.status_code == 422, r.text
        assert name in r.json()["detail"]
        assert device(c, PLUG)["card_properties"] is None
        assert audits(c, "device.settings") == []


def test_card_refusal_writes_no_other_field(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        r = patch(c, PLUG, {"hidden": True, "card_properties": ["no_such_property"]})
        assert r.status_code == 422 and "no_such_property" in r.json()["detail"]
        assert device(c, PLUG)["card_properties"] is None
        assert PLUG in listed(c)
        assert audits(c, "device.settings") == []


def test_a_stored_name_no_longer_listed_survives_a_save(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert card(c, ["energy", "power"]).status_code == 200
        feed(c, "zigbee2mqtt/bridge/devices", plug_with(without="energy"))
        assert "energy" not in [p["property"] for p in device(c, PLUG)["properties"]]
        assert device(c, PLUG)["card_properties"] == ["energy", "power"]
        assert card(c, ["power", "energy"]).status_code == 200
        r = card(c, ["energy", "current_summ"])
        assert r.status_code == 422 and "current_summ" in r.json()["detail"]
        assert device(c, PLUG)["card_properties"] == ["power", "energy"]


def test_card_refusal_order(settings: Settings) -> None:
    with stack(settings) as c:
        r = card(c, ["no_such_property"])
        assert r.status_code == 409, r.text
        r = card(c, [])
        assert r.status_code == 422 and "card_properties" in reason(r)
        assert card(c, ["power"], "0xffffffffffffffff").status_code == 404
        assert audits(c, "device.settings") == []


@pytest.mark.parametrize("who", [VIEWER, OPERATOR])
def test_only_an_admin_chooses_the_card(settings: Settings, who: dict[str, str]) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert card(c, ["power"], headers=who).status_code == 403
        assert device(c, PLUG)["card_properties"] is None


# ---------------------------------------------------------------- labels (device-labels.md)
def label(c: TestClient, body: Any, dev: str = PLUG, headers: dict[str, str] = H) -> Any:
    return patch(c, dev, {"label": body}, headers)


def labels_cfg(**devices: dict[str, Any]) -> SiteConfig:
    """Only the given device entries, unlike ``config``."""
    return site_config(kinds=KINDS, types=TYPES, devices=devices, panels=[HEATER])


def forget_labels(c: TestClient) -> None:
    """The state of an install switched before labels moved: no labels, no copy recorded."""

    async def go() -> None:
        async with svc(c).storage.engine.begin() as conn:
            await conn.execute(kv.delete().where(kv.c.key == "device_settings.labels"))
            await conn.execute(device_settings.update().values(label=None))

    c.portal.call(go)  # type: ignore[union-attr]


def has_kv(c: TestClient, key: str) -> bool:
    async def go() -> bool:
        async with svc(c).storage.engine.connect() as conn:
            q = select(kv.c.key).where(kv.c.key == key)
            return (await conn.execute(q)).first() is not None

    return c.portal.call(go)  # type: ignore[union-attr]


def test_label_is_stored_answered_and_audited(settings: Settings) -> None:
    with stack(settings) as c:
        assert device(c, TH)["stored_label"] is None
        assert device(c, TH)["label"] == "Greenhouse sensor"
        assert switch(c).status_code == 200
        seen = capture_bus(c)
        r = label(c, "Heater outlet")
        assert r.status_code == 200, r.text
        assert r.json()["label"] == "Heater outlet"
        assert seen.count("site") == 1
        got = device(c, PLUG)
        assert (got["label"], got["stored_label"]) == ("Heater outlet", "Heater outlet")
        items = {d["id"]: d for d in c.get("/api/v1/devices").json()["items"]}
        assert items[PLUG]["stored_label"] == "Heater outlet"
        assert label(c, None).json()["label"] is None
        got = device(c, PLUG)
        assert (got["label"], got["stored_label"]) == ("greenhouse_plug", None)
        assert [a["detail"] for a in audits(c, "device.settings")] == [
            {"label": "Heater outlet"},
            {"label": None},
        ]
        assert label(c, "  Space heater  ").json()["label"] == "Space heater"
    with stack(settings) as c:
        assert device(c, PLUG)["label"] == "Space heater"
        renamed = [
            {**d, "friendly_name": "porch_plug"} if zigbee_id(d.get("ieee_address")) == PLUG else d
            for d in bridge_devices()
        ]
        feed(c, "zigbee2mqtt/bridge/devices", renamed)
        assert device(c, PLUG)["label"] == "Space heater"


@pytest.mark.parametrize("body", ["", "   ", "x" * 61, "a\x07b", 5, ["a"]])
def test_label_refused(settings: Settings, body: Any) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        r = label(c, body)
        assert r.status_code == 422, r.text
        assert "label" in str(r.json()) and "extra" not in str(r.json()).lower()
        assert device(c, PLUG)["stored_label"] is None
        assert audits(c, "device.settings") == []


def test_label_of_sixty_accepted_and_order(settings: Settings) -> None:
    with stack(settings) as c:
        assert label(c, "x" * 61).status_code == 422  # shape first, before the switch
        r = label(c, "Fine")
        assert r.status_code == 409, r.text
        assert switch(c).status_code == 200
        assert label(c, "x" * 60).status_code == 200
        assert label(c, "Fine", "0xffffffffffffffff").status_code == 404
        handle(c, "zigbee2mqtt/stray", '{"temperature": 20}', T0)
        r = label(c, "Fine", svc(c).registry.get("stray").id)
        assert r.status_code == 409 and "device list" in r.json()["detail"]
        assert len(audits(c, "device.settings")) == 1  # the 60-character label only


@pytest.mark.parametrize("who", [VIEWER, OPERATOR])
def test_only_an_admin_labels(settings: Settings, who: dict[str, str]) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert label(c, "Mine", headers=who).status_code == 403
        assert device(c, PLUG)["stored_label"] is None


def test_switch_copies_labels(settings: Settings) -> None:
    cfg = labels_cfg(
        greenhouse_th={"label": "By name"},
        **{PLUG: {"label": "By address"}},
        outdoor_th={"label": "   "},
        nosuch={"label": "Ghost"},
    )
    with stack(settings, cfg) as c:
        body = preview(c).json()
        assert body["unresolved"] == ["devices.nosuch"] and body["invalid"] == []
        assert switch(c).status_code == 200
        assert device(c, TH)["stored_label"] == "By name"
        assert device(c, PLUG)["stored_label"] == "By address"
        assert device(c, OUTDOOR)["stored_label"] is None
        assert device(c, OUTDOOR)["label"] == "outdoor_th"
        assert has_kv(c, "device_settings.labels")


def test_switch_refuses_a_label_clean_text_refuses(settings: Settings) -> None:
    with stack(settings, labels_cfg(greenhouse_th={"label": "x" * 61})) as c:
        r = switch(c)
        assert r.status_code == 422, r.text
        assert any(i.startswith("devices.greenhouse_th.label:") for i in r.json()["invalid"])


def test_start_copies_labels_once_on_an_install_already_switched(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    cfg = labels_cfg(
        greenhouse_th={"label": "Shadowed", "stale_after": "3h"},
        **{TH: {"label": "Greenhouse sensor"}},  # the ID key wins over the friendly-name key
        outdoor_th={"label": "a\x07b"},
        greenhouse_plug={"label": "   "},
        nosuch={"label": "Ghost"},
    )
    with stack(settings, labels_cfg(greenhouse_th={"stale_after": "3h"})) as c:
        assert switch(c).status_code == 200
        assert patch(c, PLUG, {"hidden": True}).status_code == 200
        forget_labels(c)
    with caplog.at_level(logging.WARNING), stack(settings, cfg) as c:
        assert device(c, TH)["stored_label"] == "Greenhouse sensor"
        assert device(c, TH)["stale_after"] == "3h"
        assert device(c, OUTDOOR)["stored_label"] is None
        assert svc(c).device_settings.hidden(svc(c).registry.by_id[PLUG])
        assert has_kv(c, "device_settings.labels")
        [row] = audits(c, "device_settings.labels")
        assert row["actor"] == "sensable"
        assert row["detail"]["copied"] == 1
        assert row["detail"]["unresolved"] == ["devices.greenhouse_th", "devices.nosuch"]
        [bad] = row["detail"]["invalid"]
        assert bad.startswith("devices.outdoor_th.label: ")
    assert any("devices.nosuch" in r.getMessage() for r in caplog.records)
    edited = labels_cfg(greenhouse_th={"label": "Edited"})
    with stack(settings, edited) as c:
        assert device(c, TH)["stored_label"] == "Greenhouse sensor"
        assert len(audits(c, "device_settings.labels")) == 1


def test_start_copies_nothing_before_the_switch(settings: Settings) -> None:
    with stack(settings) as c:
        pass
    with stack(settings) as c:
        assert audits(c, "device_settings.labels") == []
        assert not has_kv(c, "device_settings.labels")
        assert device(c, TH)["label"] == "Greenhouse sensor"


def test_the_stored_label_is_what_every_reader_shows(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert label(c, "Aardvark", TH).status_code == 200
        dev = svc(c).registry.by_id[TH]
        assert svc(c).panel_context.label(dev) == "Aardvark"
        assert label(c, "Aaa", OUTDOOR).status_code == 200  # "Outdoor" in the file sorts last
        assert svc(c).registry.visible()[0].id == OUTDOOR
        handle(c, "zigbee2mqtt/greenhouse_th/availability", '{"state": "offline"}', T0)
        c.portal.call(svc(c).alerts.tick, T0)  # type: ignore[union-attr]
        [alert] = [a for a in c.get("/api/v1/alerts").json() if a["device_id"] == TH]
        assert alert["device_label"] == "Aardvark"
        assert label(c, "Zebra", TH).status_code == 200
        [alert] = [a for a in c.get("/api/v1/alerts").json() if a["device_id"] == TH]
        assert alert["device_label"] == "Zebra"

        async def bodies() -> list[str]:
            async with svc(c).storage.engine.connect() as conn:
                q = select(alert_events.c.body).where(alert_events.c.device_id == TH)
                return list((await conn.execute(q)).scalars())

        assert c.portal.call(bodies) == ["Aardvark"]  # type: ignore[union-attr]
