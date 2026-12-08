# SPDX-License-Identifier: Apache-2.0
"""Locations managed from the UI, stored in the database (docs/adr/0017-manage-locations-from-the-zbui-ui.md)."""

from __future__ import annotations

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
from sensable.push import generate_vapid_pem
from sensable.storage.tables import audit_log
from sensable.transports.zigbee2mqtt.catalog import zigbee_id

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

H = {"X-Requested-With": "sensable"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
OPERATOR = {**H, "X-Test-User": "op@example.com"}
TH = "zigbee:0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "zigbee:0xa4c1380000000002"  # outdoor_th
PLUG = "zigbee:0x282c020000000003"  # greenhouse_plug
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(settings, cfg or site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        yield c


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def switch(c: TestClient) -> Any:
    return c.post("/api/v1/locations/import", headers=H)


def site(c: TestClient) -> dict[str, Any]:
    r = c.get("/api/v1/site")
    assert r.status_code == 200, r.text
    return r.json()


def loc_ids(c: TestClient) -> list[str]:
    return [x["id"] for x in site(c)["locations"]]


def device_loc(c: TestClient, dev: str) -> str | None:
    loc = c.get(f"/api/v1/devices/{dev}").json()["location"]
    return loc["id"] if loc else None


def create(c: TestClient, name: str, parent: str | None = None, **kw: Any) -> Any:
    body: dict[str, Any] = {"name": name}
    if parent is not None:
        body["parent"] = parent
    return c.post("/api/v1/locations", json=body, headers=kw.get("headers", H))


def move(c: TestClient, dev: str, loc: str | None, headers: dict[str, str] | None = None) -> Any:
    return c.put(f"/api/v1/devices/{dev}/location", json={"location": loc}, headers=headers or H)


def audits(c: TestClient, action: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            q = select(audit_log).where(audit_log.c.action == action).order_by(audit_log.c.id)
            return [dict(r) for r in (await conn.execute(q)).mappings().all()]

    return c.portal.call(go)  # type: ignore[union-attr]


def temp(c: TestClient, v: float, at: datetime) -> None:
    c.portal.call(  # type: ignore[union-attr]
        svc(c).transports.handle,
        "zigbee2mqtt/greenhouse_th",
        f'{{"temperature": {v}}}'.encode(),
        at,
    )


def capture_alerts(c: TestClient) -> list[Any]:
    events: list[Any] = []

    async def cap(ev: Any) -> None:
        events.append(ev)

    svc(c).alerts.listeners = [cap]
    return events


def capture_bus(c: TestClient) -> list[str]:
    seen: list[str] = []
    bus = svc(c).bus
    real = bus.publish

    def pub(event: str, data: dict[str, Any]) -> None:
        seen.append(event)
        real(event, data)

    bus.publish = pub
    return seen


def kinds(events: list[Any], rule: str = "greenhouse-too-cold") -> list[str]:
    return [e.kind for e in events if e.rule.id == rule]


def alert_state(c: TestClient, rule: str, dev: str) -> str | None:
    st = svc(c).alerts.states.get(f"{rule}|{dev}")
    return st.state if st else None


# ---------------------------------------------------------------- config mode
def test_config_mode_is_the_default_and_behaves_as_today(settings: Settings) -> None:
    with stack(settings) as c:
        s = site(c)
        assert s["locations_source"] == "config"
        assert [x["id"] for x in s["locations"]] == ["greenhouse", "porch"]
        assert device_loc(c, TH) == "greenhouse"
        assert device_loc(c, OUTDOOR) == "porch"


def test_config_mode_follows_a_rename_as_today(settings: Settings) -> None:
    with stack(settings) as c:
        renamed = [
            {**d, "friendly_name": "bench"} if zigbee_id(d["ieee_address"]) == TH else d
            for d in bridge_devices()
        ]
        feed(c, "zigbee2mqtt/bridge/devices", renamed)
        # The devices.greenhouse_th entry no longer matches the renamed device.
        assert device_loc(c, TH) is None


def test_writes_are_refused_in_config_mode(settings: Settings) -> None:
    with stack(settings) as c:
        rs = [
            create(c, "Shed"),
            c.patch("/api/v1/locations/porch", json={"name": "Deck"}, headers=H),
            c.put("/api/v1/locations/order", json={"ids": ["porch", "greenhouse"]}, headers=H),
            c.delete("/api/v1/locations/porch", headers=H),
            move(c, TH, "porch"),
        ]
        assert [r.status_code for r in rs] == [409] * 5
        assert all("import" in r.json()["detail"] for r in rs)
        assert loc_ids(c) == ["greenhouse", "porch"] and device_loc(c, TH) == "greenhouse"


# ---------------------------------------------------------------- switch
def test_preview_then_switch_copies_config_into_the_database(settings: Settings) -> None:
    cfg = site_config(
        locations=[
            {"id": "garden", "name": "Garden"},
            {"id": "greenhouse", "name": "Greenhouse", "parent": "garden"},
            {"id": "porch", "name": "  Porch  "},
        ],
        devices={
            "greenhouse_th": {"location": "greenhouse"},
            "outdoor_th": {"location": "porch", "hidden": True},
            "greenhouse_plug": {"label": "Plug"},
            "ghost_th": {"location": "porch"},
            "not_paired": {"location": "garden"},
        },
    )
    with stack(settings, cfg) as c:
        feed(c, "zigbee2mqtt/ghost_th", {"temperature": 1})  # a placeholder, not in the catalog
        want = {"locations": 3, "devices": 2, "unresolved": ["ghost_th", "not_paired"]}
        r = c.get("/api/v1/locations/import")
        assert r.status_code == 200 and r.json() == want
        assert site(c)["locations_source"] == "config"
        assert audits(c, "location.import") == []

        r = switch(c)
        assert r.status_code == 200, r.text
        assert r.json() == want
        s = site(c)
        assert s["locations_source"] == "database"
        assert [(x["id"], x["name"], x["parent"]) for x in s["locations"]] == [
            ("garden", "Garden", None),
            ("greenhouse", "Greenhouse", "garden"),
            ("porch", "Porch", None),
        ]
        assert device_loc(c, TH) == "greenhouse"
        assert device_loc(c, PLUG) is None
        [a] = audits(c, "location.import")
        assert a["actor"] == "admin@example.com" and a["detail"] == want

        assert switch(c).status_code == 409
        assert c.get("/api/v1/locations/import").status_code == 409


@pytest.mark.parametrize("name", ["x" * 61, "Bad\nname", "Tab\there", "   ", "", "zero​width\x00"])
def test_switch_refuses_a_config_breaching_the_limits(settings: Settings, name: str) -> None:
    cfg = site_config(
        locations=[{"id": "greenhouse", "name": "Greenhouse"}, {"id": "porch", "name": name}]
    )
    with stack(settings, cfg) as c:
        for r in (c.get("/api/v1/locations/import"), switch(c)):
            assert r.status_code == 422, r.text
            assert "porch" in r.json()["detail"]
        assert site(c)["locations_source"] == "config"


def test_switch_refuses_more_than_200_locations(settings: Settings) -> None:
    cfg = site_config(
        locations=[{"id": f"l{i}", "name": f"L{i}"} for i in range(201)],
        devices={},
        alerts={},
    )
    with stack(settings, cfg) as c:
        assert switch(c).status_code == 422
        assert site(c)["locations_source"] == "config"


def test_ignored_config_is_logged_at_start(settings: Settings, caplog: Any) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
    caplog.clear()
    with caplog.at_level(logging.WARNING), stack(settings):
        pass
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("2 locations" in m and "3 device locations" in m for m in msgs), msgs


# ---------------------------------------------------------------- create
def test_create_derives_ids_and_appends(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = create(c, "  Potting Shed! ")
        assert r.status_code == 201, r.text
        assert r.json() == {"id": "potting-shed", "name": "Potting Shed!", "parent": None}
        assert create(c, "potting  shed").json()["id"] == "potting-shed-2"
        assert create(c, "温室").json()["id"] == "location"
        assert create(c, "温室 two").json()["id"] == "two"
        long = create(c, "a" * 58 + " b").json()["id"]  # 60 characters; the cut leaves "-"
        assert long == "a" * 58 and len(long) <= 63
        assert create(c, "Bench", parent="greenhouse").json()["parent"] == "greenhouse"
        assert loc_ids(c) == [
            "greenhouse",
            "porch",
            "potting-shed",
            "potting-shed-2",
            "location",
            "two",
            "a" * 58,
            "bench",
        ]
        assert create(c, "Nope", parent="nowhere").status_code == 422
        [first, *_] = audits(c, "location.create")
        assert first["actor"] == "admin@example.com"
        assert first["target"] == "potting-shed"
        assert first["detail"] == {"name": "Potting Shed!", "parent": None}


def test_id_suffix_fits_at_the_cap(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        name = "n" * 60
        ids = [create(c, name).json()["id"] for _ in range(198)]
        assert ids[0] == "n" * 59 and ids[-1] == "n" * 59 + "-198"
        assert all(len(i) <= 63 for i in ids)
        assert create(c, name).status_code == 422  # a 201st location


@pytest.mark.parametrize("name", ["", "   ", "x" * 61, "a\nb", "in\x85side", "￾"])
def test_invalid_names_are_refused(settings: Settings, name: str) -> None:
    with stack(settings) as c:
        switch(c)
        assert create(c, name).status_code == 422
        assert c.patch("/api/v1/locations/porch", json={"name": name}, headers=H).status_code == 422
        assert loc_ids(c) == ["greenhouse", "porch"]
        assert site(c)["locations"][1]["name"] == "Porch"


def test_sixty_characters_after_trimming_are_accepted(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        assert create(c, "  " + "x" * 60 + "﻿").status_code == 201


# ---------------------------------------------------------------- edit
def test_patch_renames_and_reparents(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        create(c, "Garden")
        url = "/api/v1/locations/greenhouse"
        r = c.patch(url, json={"parent": "garden"}, headers=H)
        assert r.status_code == 200 and r.json() == {
            "id": "greenhouse",
            "name": "Greenhouse",
            "parent": "garden",
        }
        r = c.patch(url, json={"name": "Glasshouse"}, headers=H)
        assert r.json() == {"id": "greenhouse", "name": "Glasshouse", "parent": "garden"}
        assert c.patch(url, json={"parent": None}, headers=H).json()["parent"] is None
        assert device_loc(c, TH) == "greenhouse"
        assert c.get(f"/api/v1/devices/{TH}").json()["location"]["name"] == "Glasshouse"
        [*_, last] = audits(c, "location.update")
        assert last["target"] == "greenhouse" and last["detail"] == {"parent": None}


def test_patch_refusals(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        create(c, "Bench", parent="greenhouse")
        create(c, "Tray", parent="bench")
        url = "/api/v1/locations/greenhouse"
        assert c.patch(url, json={}, headers=H).status_code == 422
        assert c.patch(url, json={"name": None}, headers=H).status_code == 422
        assert c.patch(url, json={"parent": "greenhouse"}, headers=H).status_code == 422
        assert c.patch(url, json={"parent": "bench"}, headers=H).status_code == 422
        assert c.patch(url, json={"parent": "tray"}, headers=H).status_code == 422
        assert c.patch(url, json={"parent": "nowhere"}, headers=H).status_code == 422
        assert c.patch("/api/v1/locations/nope", json={"name": "X"}, headers=H).status_code == 404
        assert [x["parent"] for x in site(c)["locations"]] == [None, None, "greenhouse", "bench"]


# ---------------------------------------------------------------- order
def test_order(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        create(c, "Shed")
        url = "/api/v1/locations/order"
        r = c.put(url, json={"ids": ["shed", "porch", "greenhouse"]}, headers=H)
        assert r.status_code == 204, r.text
        assert loc_ids(c) == ["shed", "porch", "greenhouse"]
        for bad in (
            ["shed", "porch"],
            ["shed", "porch", "greenhouse", "greenhouse"],
            ["shed", "porch", "greenhouse", "nowhere"],
            ["shed", "porch", "porch"],
        ):
            assert c.put(url, json={"ids": bad}, headers=H).status_code == 422
        assert loc_ids(c) == ["shed", "porch", "greenhouse"]
        [a] = audits(c, "location.order")
        assert a["detail"] == {"ids": ["shed", "porch", "greenhouse"]}


# ---------------------------------------------------------------- delete
def test_delete_unassigns_devices(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        assert c.delete("/api/v1/locations/porch", headers=H).status_code == 204
        assert loc_ids(c) == ["greenhouse"]
        assert device_loc(c, OUTDOOR) is None
        assert c.delete("/api/v1/locations/porch", headers=H).status_code == 404
        # The id can be created again, and the device is not silently put back.
        assert create(c, "Porch").json()["id"] == "porch"
        assert device_loc(c, OUTDOOR) is None
        [a] = audits(c, "location.delete")
        assert a["target"] == "porch"


def test_delete_refused_with_children_or_rule_references(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        create(c, "Bench", parent="porch")
        r = c.delete("/api/v1/locations/porch", headers=H)
        assert r.status_code == 409
        r = c.delete("/api/v1/locations/greenhouse", headers=H)
        assert r.status_code == 409 and "greenhouse-too-cold" in r.json()["detail"]
        assert loc_ids(c) == ["greenhouse", "porch", "bench"]


# ---------------------------------------------------------------- move a device
def test_move_a_device(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = move(c, TH, "porch")
        assert r.status_code == 200, r.text
        assert r.json()["id"] == TH and r.json()["location"]["id"] == "porch"
        porch = c.get("/api/v1/devices", params={"location": "porch"}).json()["items"]
        assert {d["id"] for d in porch} == {TH, OUTDOOR}
        assert move(c, TH, None).json()["location"] is None
        [*_, a] = audits(c, "device.location")
        assert a["target"] == TH and a["detail"] == {"location": None}


def test_move_survives_a_rename(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        move(c, TH, "porch")
        renamed = [
            {**d, "friendly_name": "bench"} if zigbee_id(d["ieee_address"]) == TH else d
            for d in bridge_devices()
        ]
        feed(c, "zigbee2mqtt/bridge/devices", renamed)
        assert device_loc(c, TH) == "porch"


def test_move_refusals(settings: Settings) -> None:
    cfg = site_config(devices={"outdoor_th": {"hidden": True}})
    with stack(settings, cfg) as c:
        switch(c)
        assert move(c, TH, "nowhere").status_code == 422
        assert move(c, "nope", "porch").status_code == 404
        assert move(c, OUTDOOR, "porch").status_code == 404  # hidden
        feed(c, "zigbee2mqtt/ghost", {"temperature": 1})
        ghost = svc(c).registry.get("ghost").id
        assert move(c, ghost, "porch").status_code == 409
        feed(
            c,
            "zigbee2mqtt/bridge/devices",
            [d for d in bridge_devices() if zigbee_id(d["ieee_address"]) != PLUG],
        )
        assert move(c, PLUG, "porch").status_code == 409
        assert audits(c, "device.location") == []


# ---------------------------------------------------------------- access
def test_roles_and_csrf(settings: Settings) -> None:
    with stack(settings) as c:
        calls = [
            ("get", "/api/v1/locations/import", None),
            ("post", "/api/v1/locations/import", None),
            ("post", "/api/v1/locations", {"name": "Shed"}),
            ("patch", "/api/v1/locations/porch", {"name": "Deck"}),
            ("put", "/api/v1/locations/order", {"ids": ["porch", "greenhouse"]}),
            ("delete", "/api/v1/locations/porch", None),
            ("put", f"/api/v1/devices/{TH}/location", {"location": "porch"}),
        ]
        for who in (VIEWER, OPERATOR):
            for method, url, body in calls:
                kw: dict[str, Any] = {"headers": who}
                if body is not None:
                    kw["json"] = body
                assert c.request(method, url, **kw).status_code == 403, (who, method, url)
        for method, url, body in calls[1:]:
            kw = {"json": body} if body is not None else {}
            assert c.request(method, url, **kw).status_code == 403, (method, url)  # no CSRF
        assert site(c)["locations_source"] == "config"
        assert c.get("/api/v1/site", headers=VIEWER).json()["locations_source"] == "config"


# ---------------------------------------------------------------- live effect
def test_changes_publish_a_site_event(settings: Settings) -> None:
    with stack(settings) as c:
        seen = capture_bus(c)
        switch(c)
        create(c, "Shed")
        c.patch("/api/v1/locations/shed", json={"name": "Shed 2"}, headers=H)
        c.put("/api/v1/locations/order", json={"ids": ["shed", "porch", "greenhouse"]}, headers=H)
        move(c, TH, "shed")
        move(c, TH, None)
        c.delete("/api/v1/locations/shed", headers=H)
        assert seen.count("site") == 7
        create(c, "", parent=None)  # refused: no event
        assert seen.count("site") == 7


def test_rules_follow_the_tree(settings: Settings) -> None:
    with stack(settings) as c:
        events = capture_alerts(c)
        switch(c)
        create(c, "Bench", parent="greenhouse")
        move(c, TH, "bench")
        temp(c, 3.0, T0)  # the greenhouse rule covers its child
        assert alert_state(c, "greenhouse-too-cold", TH) == "pending"
        c.patch("/api/v1/locations/bench", json={"parent": None}, headers=H)
        # Re-parenting took the device out of the rule's scope: back to ok, no event.
        assert alert_state(c, "greenhouse-too-cold", TH) == "ok"
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=30))  # type: ignore[union-attr]
        assert alert_state(c, "greenhouse-too-cold", TH) == "ok"
        assert kinds(events) == []


def test_moving_out_of_scope_resolves_a_firing_alert(settings: Settings) -> None:
    with stack(settings) as c:
        events = capture_alerts(c)
        switch(c)
        temp(c, 3.0, T0)
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=11))  # type: ignore[union-attr]
        assert kinds(events) == ["fired"]
        move(c, TH, "porch")
        assert kinds(events) == ["fired", "resolved"]
        assert alert_state(c, "greenhouse-too-cold", TH) == "ok"
        assert [a for a in svc(c).alerts.active() if a["rule_id"] == "greenhouse-too-cold"] == []
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(hours=3))  # type: ignore[union-attr]
        assert kinds(events) == ["fired", "resolved"]  # no reminder


def test_deleting_a_location_ends_its_devices_alerts_silently(settings: Settings) -> None:
    """Its devices are left with no location (docs/specs/alerts-unplaced-devices.md)."""
    cfg = site_config(
        locations=[
            {"id": "garden", "name": "Garden"},
            {"id": "greenhouse", "name": "Greenhouse", "parent": "garden"},
        ],
        devices={"greenhouse_th": {"location": "greenhouse"}},
        alerts={
            "rules": [
                {
                    "name": "Garden cold",
                    "match": {"location": "garden"},
                    "property": "temperature",
                    "below": 4,
                }
            ]
        },
    )
    with stack(settings, cfg) as c:
        events = capture_alerts(c)
        switch(c)
        temp(c, 3.0, T0)
        assert kinds(events, "garden-cold") == ["fired"]
        assert c.delete("/api/v1/locations/greenhouse", headers=H).status_code == 204
        assert kinds(events, "garden-cold") == ["fired"]
        svc = c.app.state.svc  # type: ignore[attr-defined]
        assert svc.alerts.active() == []


# ---------------------------------------------------------------- restart
def test_database_mode_survives_restart(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        create(c, "Shed")
        move(c, TH, "shed")
    # Config changes after the switch no longer set locations.
    cfg = site_config(locations=[{"id": "greenhouse", "name": "Renamed in YAML"}], devices={})
    with stack(settings, cfg) as c:
        assert site(c)["locations_source"] == "database"
        assert [(x["id"], x["name"]) for x in site(c)["locations"]] == [
            ("greenhouse", "Greenhouse"),
            ("porch", "Porch"),
            ("shed", "Shed"),
        ]
        assert device_loc(c, TH) == "shed"
        assert device_loc(c, OUTDOOR) == "porch"


def test_rule_naming_an_id_the_database_lacks_is_logged_and_matches_nothing(
    settings: Settings, caplog: Any
) -> None:
    with stack(settings) as c:
        switch(c)
    cfg = site_config(
        locations=[
            {"id": "greenhouse", "name": "Greenhouse"},
            {"id": "porch", "name": "Porch"},
            {"id": "shed", "name": "Shed"},
        ],
        alerts={
            "rules": [
                {
                    "name": "Shed cold",
                    "match": {"location": "shed"},
                    "property": "temperature",
                    "below": 4,
                }
            ]
        },
    )
    caplog.clear()
    with caplog.at_level(logging.ERROR), stack(settings, cfg) as c:
        errs = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
        assert any("shed-cold" in m and "shed" in m for m in errs), errs
        events = capture_alerts(c)
        assert create(c, "Shed").json()["id"] == "shed"
        move(c, TH, "shed")
        temp(c, 3.0, T0)
        assert kinds(events, "shed-cold") == ["fired"]
        # A rule names it now, so it cannot be deleted.
        assert c.delete("/api/v1/locations/shed", headers=H).status_code == 409


# ---------------------------------------------------------------- push muting
@pytest.mark.parametrize(
    ("muted", "pushed"),
    [(["greenhouse"], 0), (["grounds"], 0), (["porch"], 1), ([], 1)],
)
def test_muting_follows_the_location_id_through_a_rename(
    settings: Settings, muted: list[str], pushed: int
) -> None:
    """A mute on the device's location, or on a location containing it, holds through a
    rename and a move; a mute elsewhere does not (docs/specs/user-prefs.md, rule 4)."""
    with stack(settings) as c:
        n = svc(c).notifier
        n.private_pem = generate_vapid_pem()
        sent: list[dict[str, Any]] = []

        async def fake_send(
            sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal"
        ) -> bool:
            sent.append(msg)
            return True

        n.send = fake_send
        c.get("/api/v1/me")
        user = c.portal.call(svc(c).storage.ensure_user, "admin@example.com", None)  # type: ignore[union-attr]
        c.portal.call(  # type: ignore[union-attr]
            svc(c).storage.add_push_subscription,
            user["id"],
            "https://push.example.net/a",
            "p",
            "a",
            "UA",
        )
        prefs = {"push": {"muted_locations": muted}}
        assert c.put("/api/v1/me/preferences", json=prefs, headers=H).status_code == 200
        switch(c)
        assert create(c, "Grounds").json()["id"] == "grounds"
        body = {"name": "Glasshouse", "parent": "grounds"}
        assert c.patch("/api/v1/locations/greenhouse", json=body, headers=H).status_code == 200
        events: list[Any] = []

        async def cap(ev: Any) -> None:
            events.append(ev)

        svc(c).alerts.listeners.append(cap)
        temp(c, 3.0, T0)
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=11))  # type: ignore[union-attr]
        [ev] = [e for e in events if e.rule.id == "greenhouse-too-cold"]
        assert ev.location == "Glasshouse"
        assert ev.as_dict()["location_id"] == "greenhouse"
        assert len(sent) == pushed  # unmuted is the control: the push does go out
