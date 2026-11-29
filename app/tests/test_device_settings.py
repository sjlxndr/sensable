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

from zbui.api.app import create_app
from zbui.config import Settings, SiteConfig
from zbui.storage.tables import audit_log

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

H = {"X-Requested-With": "zbui"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
OPERATOR = {**H, "X-Test-User": "op@example.com"}
TH = "0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "0xa4c1380000000002"  # outdoor_th
PLUG = "0x282c020000000003"  # greenhouse_plug
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)

HEATER = {
    "kind": "cycles",
    "id": "heater",
    "title": "Heater",
    "property": "power",
    "above": 50,
    "compare": {"device": "outdoor_th", "property": "temperature"},
}


def config(**devices: dict[str, Any]) -> SiteConfig:
    base: dict[str, dict[str, Any]] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        "greenhouse_plug": {"location": "greenhouse", "panels": [HEATER]},
    }
    base.update(devices)
    return site_config(devices=base)


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(settings, cfg or config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://zbui.test") as c:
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


def panel(**over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"kind": "cycles", "title": "Pump", "property": "power", "above": 10}
    body.update(over)
    return body


def add(c: TestClient, dev: str, body: dict[str, Any], headers: dict[str, str] = H) -> Any:
    return c.post(f"/api/v1/devices/{dev}/panels", json=body, headers=headers)


def put(c: TestClient, dev: str, pid: str, body: dict[str, Any]) -> Any:
    return c.put(f"/api/v1/devices/{dev}/panels/{pid}", json=body, headers=H)


def order(c: TestClient, dev: str, ids: list[str]) -> Any:
    return c.put(f"/api/v1/devices/{dev}/panel-order", json={"ids": ids}, headers=H)


def panel_ids(c: TestClient, dev: str) -> list[str]:
    return [p["id"] for p in device(c, dev)["panels"]]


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
    c.portal.call(svc(c).ingest.handle, topic, payload.encode(), at)  # type: ignore[union-attr]


# ---------------------------------------------------------------- source and shown settings
def test_config_mode_by_default(settings: Settings) -> None:
    cfg = config(greenhouse_th={"label": "Greenhouse sensor", "stale_after": "30m"})
    with stack(settings, cfg) as c:
        s = site(c)
        assert s["device_settings_source"] == "config"
        assert s["stale_after_default"] == "2h"
        assert device(c, TH)["stale_after"] == "30m"
        assert device(c, PLUG)["stale_after"] is None
        assert panel_ids(c, PLUG) == ["heater"]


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
        **{PLUG: {"stale_after": "1h"}},  # shadowed by the friendly-name key
    )
    with stack(settings, cfg) as c:
        r = preview(c)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body == {
            "devices": 2,
            "panels": 1,
            "unresolved": sorted(["devices.old_plug", f"devices.{PLUG}"]),
            "unresolved_compare": [],
            "invalid": [],
        }
        assert site(c)["device_settings_source"] == "config"
        r = switch(c)
        assert r.status_code == 200, r.text
        assert r.json() == body
        assert site(c)["device_settings_source"] == "database"
        assert device(c, TH)["stale_after"] == "30m"
        assert device(c, PLUG)["stale_after"] is None
        heater = device(c, PLUG)["panels"][0]
        assert heater["id"] == "heater" and heater["title"] == "Heater"
        assert heater["compare"] == {"device_id": OUTDOOR, "property": "temperature"}


def test_switch_drops_an_unusable_compare(settings: Settings) -> None:
    ghost = {**HEATER, "id": "ghost", "compare": {"device": "nowhere", "property": "temperature"}}
    cfg = config(
        outdoor_th={"hidden": True},
        greenhouse_plug={"panels": [HEATER, ghost]},
    )
    with stack(settings, cfg) as c:
        body = switch(c).json()
        assert body["panels"] == 2
        assert body["unresolved_compare"] == [
            "devices.greenhouse_plug.panels.ghost.compare.device",
            "devices.greenhouse_plug.panels.heater.compare.device",
        ]
        assert [p["compare"] for p in device(c, PLUG)["panels"]] == [None, None]
        patch(c, OUTDOOR, {"hidden": False})
        assert device(c, PLUG)["panels"][0]["compare"] is None  # dropped, not hidden


@pytest.mark.parametrize(
    ("entry", "path"),
    [
        ({"panels": [{**HEATER, "property": "pwer"}]}, "panels.heater.property"),
        ({"panels": [{**HEATER, "title": "Heat\x07er"}]}, "panels.heater.title"),
        ({"panels": [{**HEATER, "above": float("inf")}]}, "panels.heater.above"),
        (
            {"panels": [{**HEATER, "compare": {"device": "outdoor_th", "property": "nope"}}]},
            "panels.heater.compare.property",
        ),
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


def test_switch_refuses_more_than_20_panels(settings: Settings) -> None:
    many = [{**HEATER, "id": f"p{i}", "compare": None} for i in range(21)]
    with stack(settings, config(greenhouse_plug={"panels": many})) as c:
        assert [x.split(":")[0] for x in preview(c).json()["invalid"]] == [
            "devices.greenhouse_plug.panels"
        ]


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
        assert panel_ids(c, PLUG) == ["heater"]
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("1 panels" in m and "0 hidden" in m and "1 stale_after" in m for m in msgs), msgs


# ---------------------------------------------------------------- settings
def test_writes_are_refused_in_config_mode(settings: Settings) -> None:
    with stack(settings) as c:
        rs = [
            patch(c, TH, {"hidden": True}),
            add(c, PLUG, panel()),
            put(c, PLUG, "heater", panel()),
            c.delete(f"/api/v1/devices/{PLUG}/panels/heater", headers=H),
            order(c, PLUG, ["heater"]),
        ]
        assert [r.status_code for r in rs] == [409] * 5
        assert all("import" in r.json()["detail"] for r in rs)
        assert panel_ids(c, PLUG) == ["heater"] and TH in listed(c)


def test_hide_and_unhide(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = patch(c, OUTDOOR, {"hidden": True})
        assert r.status_code == 200, r.text
        assert r.json() == {"hidden": True, "stale_after": None}
        assert OUTDOOR not in listed(c)
        assert c.get(f"/api/v1/devices/{OUTDOOR}").status_code == 404
        assert [d["id"] for d in c.get("/api/v1/device-settings/hidden").json()] == [OUTDOOR]
        assert device(c, PLUG)["panels"][0]["compare"] is None  # compare device hidden
        assert patch(c, OUTDOOR, {"hidden": False}).status_code == 200
        assert OUTDOOR in listed(c)
        assert device(c, PLUG)["panels"][0]["compare"] == {
            "device_id": OUTDOOR,
            "property": "temperature",
        }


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


# ---------------------------------------------------------------- panels
def test_add_change_order_remove(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, PLUG, panel(title="  Pump  "))
        assert r.status_code == 201, r.text
        assert r.json() == {
            "kind": "cycles",
            "id": "pump",
            "title": "Pump",
            "property": "power",
            "above": 10.0,
            "compare": None,
        }
        assert add(c, PLUG, panel(title="Pump")).json()["id"] == "pump-2"
        assert add(c, PLUG, panel(title="!!!", property="state")).json()["id"] == "panel"
        assert panel_ids(c, PLUG) == ["heater", "pump", "pump-2", "panel"]
        r = put(c, PLUG, "pump", panel(title="Well pump", above=5))
        assert r.status_code == 200, r.text
        assert r.json()["id"] == "pump" and r.json()["title"] == "Well pump"
        r = put(c, PLUG, "heater", panel(title="Heater"))  # omitted compare removes it
        assert r.json()["compare"] is None
        assert order(c, PLUG, ["panel", "pump-2", "pump", "heater"]).status_code == 204
        assert panel_ids(c, PLUG) == ["panel", "pump-2", "pump", "heater"]
        assert c.delete(f"/api/v1/devices/{PLUG}/panels/pump-2", headers=H).status_code == 204
        assert panel_ids(c, PLUG) == ["panel", "pump", "heater"]
        r = c.get(f"/api/v1/devices/{PLUG}/panels/pump/cycles")
        assert r.status_code == 200, r.text


def test_panel_with_compare(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        body = panel(compare={"device_id": OUTDOOR, "property": "temperature"})
        r = add(c, PLUG, body)
        assert r.status_code == 201, r.text
        assert r.json()["compare"] == {"device_id": OUTDOOR, "property": "temperature"}


def test_unknown_panel_is_404(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        assert put(c, PLUG, "heater", panel()).status_code == 200
        r = put(c, PLUG, "nope", panel())
        assert r.status_code == 404 and r.json()["detail"] == "panel not found"
        assert c.delete(f"/api/v1/devices/{PLUG}/panels/nope", headers=H).status_code == 404


@pytest.mark.parametrize("ids", [["heater", "heater"], [], ["heater", "nope"], ["nope"]])
def test_order_must_list_every_panel_once(settings: Settings, ids: list[str]) -> None:
    with stack(settings) as c:
        switch(c)
        assert order(c, PLUG, ids).status_code == 422
        assert panel_ids(c, PLUG) == ["heater"]


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({"title": ""}, "title"),
        ({"title": "   "}, "title"),
        ({"title": "x" * 61}, "title"),
        ({"title": "Pu\x00mp"}, "title"),
        ({"property": "nope"}, "property"),
        ({"property": "power_on_behavior"}, "property"),  # enum
        ({"above": "inf"}, "above"),
        ({"above": "nan"}, "above"),
        ({"compare": {"device_id": "outdoor_th", "property": "temperature"}}, "device_id"),
        ({"compare": {"device_id": "0xffffffffffffffff", "property": "temperature"}}, "device_id"),
        ({"compare": {"device_id": OUTDOOR, "property": "nope"}}, "property"),
        ({"compare": {"device_id": OUTDOOR, "property": "temperature", "extra": 1}}, "extra"),
        ({"kind": "other"}, "kind"),
        ({"extra": 1}, "extra"),
    ],
)
def test_panel_refusals(settings: Settings, over: dict[str, Any], field: str) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, PLUG, panel(**over))
        assert r.status_code == 422, r.text
        assert field in r.text
        assert put(c, PLUG, "heater", panel(**over)).status_code == 422
        assert panel_ids(c, PLUG) == ["heater"]


def test_order_refuses_unknown_fields(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        url = f"/api/v1/devices/{PLUG}/panel-order"
        r = c.put(url, json={"ids": ["heater"], "extra": 1}, headers=H)
        assert r.status_code == 422 and "extra" in r.text
        assert c.put(url, json={"ids": ["heater"]}, headers=H).status_code == 204


def test_compare_property_must_be_numeric(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        body = panel(property="temperature", compare={"device_id": PLUG, "property": "state"})
        r = add(c, TH, body)  # state is binary
        assert r.status_code == 422 and "compare.property" in r.text
        body["compare"]["property"] = "power"
        assert add(c, TH, body).status_code == 201


def test_compare_with_a_device_outside_the_device_list_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        handle(c, "zigbee2mqtt/stray", '{"temperature": 20}', T0)
        stray = svc(c).registry.get("stray").id
        r = add(c, PLUG, panel(compare={"device_id": stray, "property": "temperature"}))
        assert r.status_code == 422 and "compare.device_id" in r.json()["detail"]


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


def test_concurrent_edits_take_one_lock(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        admin = svc(c).device_settings_admin
        dev = svc(c).registry.by_id[PLUG]

        async def both() -> list[Any]:
            return await asyncio.gather(
                admin.add_panel("admin@example.com", dev, panel(title="Pump", above=10.0)),
                admin.add_panel("admin@example.com", dev, panel(title="Fan", above=10.0)),
            )

        c.portal.call(both)  # type: ignore[union-attr]
        assert sorted(panel_ids(c, PLUG)) == ["fan", "heater", "pump"]


def test_compare_with_a_hidden_device_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        patch(c, TH, {"hidden": True})
        r = add(c, PLUG, panel(compare={"device_id": TH, "property": "temperature"}))
        assert r.status_code == 422 and "device_id" in r.text


def test_at_most_20_panels(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for i in range(19):
            assert add(c, PLUG, panel(title=f"P{i}")).status_code == 201
        r = add(c, PLUG, panel(title="One too many"))
        assert r.status_code == 422 and "20" in r.json()["detail"]


def test_title_markup_is_kept_verbatim(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        title = "<img src=x onerror=alert(1)>"
        r = add(c, PLUG, panel(title=title))
        assert r.status_code == 201, r.text
        assert device(c, PLUG)["panels"][-1]["title"] == title


# ---------------------------------------------------------------- refusals
def routes(dev: str) -> list[tuple[str, str, dict[str, Any] | None]]:
    return [
        ("GET", "/api/v1/device-settings/import", None),
        ("POST", "/api/v1/device-settings/import", None),
        ("GET", "/api/v1/device-settings/hidden", None),
        ("PATCH", f"/api/v1/devices/{dev}/settings", {"hidden": True}),
        ("POST", f"/api/v1/devices/{dev}/panels", panel()),
        ("PUT", f"/api/v1/devices/{dev}/panels/heater", panel()),
        ("DELETE", f"/api/v1/devices/{dev}/panels/heater", None),
        ("PUT", f"/api/v1/devices/{dev}/panel-order", {"ids": ["heater"]}),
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
        assert panel_ids(c, PLUG) == ["heater"]


def test_unknown_hidden_and_outside_devices(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, body in routes("0xffffffffffffffff")[3:]:
            assert c.request(method, url, json=body, headers=H).status_code == 404
        patch(c, PLUG, {"hidden": True})
        for method, url, body in routes(PLUG)[4:]:
            assert c.request(method, url, json=body, headers=H).status_code == 404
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
        add(c, PLUG, panel())
        put(c, PLUG, "pump", panel(title="Pump 2"))
        order(c, PLUG, ["pump", "heater"])
        c.delete(f"/api/v1/devices/{PLUG}/panels/pump", headers=H)
        add(c, PLUG, panel(title=""))  # refused: no event
        assert seen.count("site") == 6


def test_changes_are_audited(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        patch(c, TH, {"hidden": True})
        add(c, PLUG, panel())
        put(c, PLUG, "pump", panel(above=20))
        order(c, PLUG, ["pump", "heater"])
        c.delete(f"/api/v1/devices/{PLUG}/panels/pump", headers=H)
        imp = audits(c, "device_settings.import")
        assert len(imp) == 1 and imp[0]["target"] is None and imp[0]["detail"]["panels"] == 1
        for action, detail in [
            ("device.settings", {"hidden": True}),
            ("device.panel.create", {"id": "pump", "title": "Pump"}),
            ("device.panel.update", {"id": "pump", "above": 20.0}),
            ("device.panel.order", {"ids": ["pump", "heater"]}),
            ("device.panel.delete", {"id": "pump"}),
        ]:
            rows = audits(c, action)
            assert len(rows) == 1, action
            target = TH if action == "device.settings" else PLUG
            assert rows[0]["actor"] == "admin@example.com" and rows[0]["target"] == target
            assert detail.items() <= rows[0]["detail"].items(), (action, rows[0]["detail"])


# ---------------------------------------------------------------- rename
def test_compare_survives_a_rename_and_name_refs_follow_the_mode(settings: Settings) -> None:
    with stack(settings) as c:
        refs = c.get(f"/api/v1/devices/{OUTDOOR}/name").json()["name_refs"]
        assert "devices.greenhouse_plug.panels.heater.compare.device" in refs
        assert "devices.outdoor_th" in refs  # label and location
        switch(c)
        refs = c.get(f"/api/v1/devices/{OUTDOOR}/name").json()["name_refs"]
        assert not any("compare" in r for r in refs)
        assert "devices.outdoor_th" in refs  # its label still comes from the file
        renamed = [
            {**d, "friendly_name": "porch_th"} if d.get("ieee_address") == OUTDOOR else d
            for d in bridge_devices()
        ]
        feed(c, "zigbee2mqtt/bridge/devices", renamed)
        assert device(c, PLUG)["panels"][0]["compare"] == {
            "device_id": OUTDOOR,
            "property": "temperature",
        }
