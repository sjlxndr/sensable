# SPDX-License-Identifier: Apache-2.0
"""Device kinds an admin makes in Sensable, and designations of a kinded type
(docs/specs/designation-kinds.md, acceptance criteria 3 and 4), with the throwaway ``probe_kinded``
type, so they pass with every type folder deleted."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig, site_config_schema
from sensable.designations import kind as designation_kind
from sensable.discovery import DiscoveryError
from sensable.storage.tables import audit_log, device_settings

from .conftest import HeaderVerifier, site_config
from .kinds import PROBE, PROBE_KINDED, PROBE_TYPE
from .transports import TRANSPORTS, devices, listed

H = {"X-Requested-With": "sensable"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
NOBODY = {**H, "X-Test-User": ""}
TH = "bench:0xa4c1380000000001"  # greenhouse_th, labelled Greenhouse sensor
OUTDOOR = "bench:0xa4c1380000000002"  # outdoor_th, labelled Outdoor
PLUG = "bench:0x282c020000000003"  # greenhouse_plug
TYPES = [PROBE_TYPE, PROBE_KINDED]
URL = "/api/v1/device-kinds"
CONFIG_MODE = "device kinds are managed in Sensable once device settings are"


def config(**over: Any) -> SiteConfig:
    return site_config(kinds=[PROBE], types=TYPES, **over)


@contextmanager
def stack(settings: Settings, *, switched: bool = True) -> Iterator[TestClient]:
    app = create_app(
        settings,
        config(),
        kinds=[PROBE],
        types=TYPES,
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        devices(c)
        if switched:
            r = c.post("/api/v1/device-settings/import", headers=H)
            assert r.status_code == 200, r.text
        yield c


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def kinds(c: TestClient, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
    r = c.get(URL, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def add(c: TestClient, name: Any, headers: dict[str, str] = H) -> Any:
    return c.post(URL, json={"name": name}, headers=headers)


def added(c: TestClient, name: str) -> str:
    r = add(c, name)
    assert r.status_code == 201, r.text
    return r.json()["id"]  # type: ignore[no-any-return]


def rename(c: TestClient, kind_id: str, name: Any, headers: dict[str, str] = H) -> Any:
    return c.patch(f"{URL}/{kind_id}", json={"name": name}, headers=headers)


def remove(c: TestClient, kind_id: str, headers: dict[str, str] = H) -> Any:
    return c.delete(f"{URL}/{kind_id}", headers=headers)


def kinded(device_kind: str, name: str = "Grow light", prop: str = "temperature") -> dict[str, Any]:
    return {"kind": "probe_kinded", "device_kind": device_kind, "name": name, "property": prop}


def designate(c: TestClient, dev: str, designation: Any) -> Any:
    return c.patch(f"/api/v1/devices/{dev}/settings", json={"designation": designation}, headers=H)


def designated(
    c: TestClient, dev: str, device_kind: str, name: str = "Grow light", prop: str = "temperature"
) -> None:
    r = designate(c, dev, kinded(device_kind, name, prop))
    assert r.status_code == 200, r.text


def audits(c: TestClient, action: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            q = select(audit_log).where(audit_log.c.action == action).order_by(audit_log.c.id)
            return [dict(r) for r in (await conn.execute(q)).mappings().all()]

    return c.portal.call(go)  # type: ignore[union-attr]


def stored_designation(c: TestClient, dev: str) -> Any:
    async def go() -> Any:
        async with svc(c).storage.engine.connect() as conn:
            q = select(device_settings.c.designation).where(device_settings.c.device_id == dev)
            return (await conn.execute(q)).scalar()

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


def problem(r: Any, status: int, detail: str) -> None:
    assert (r.status_code, r.json()["detail"]) == (status, detail), r.text


# ---------------------------------------------------------------- the list (Behavior 7)
def test_the_list_is_sorted_by_name_ignoring_case_with_used_by_for_a_viewer(
    settings: Settings,
) -> None:
    with stack(settings) as c:
        porch, bulb, aquarium = (added(c, n) for n in ("porch light", "Bulb", "aquarium"))
        designated(c, TH, bulb)
        designated(c, PLUG, bulb, "Pump", "power")
        designated(c, OUTDOOR, porch)
        listed(c, [TH, PLUG])  # the outdoor sensor leaves its transport's device list
        assert kinds(c, VIEWER) == [
            {"id": aquarium, "name": "aquarium", "used_by": 0},
            {"id": bulb, "name": "Bulb", "used_by": 2},
            {"id": porch, "name": "porch light", "used_by": 0},
        ]


def test_the_list_reads_in_config_mode(settings: Settings) -> None:
    with stack(settings, switched=False) as c:
        assert kinds(c, VIEWER) == []


# ---------------------------------------------------------------- writes (Behaviors 8 to 11)
def test_add_rename_and_remove_with_audit_rows_and_the_site_event(settings: Settings) -> None:
    with stack(settings) as c:
        events = capture_bus(c)
        r = add(c, "  Light ")
        assert r.status_code == 201, r.text
        assert r.json() == {"id": "light", "name": "Light", "used_by": 0}
        assert events == ["site"]
        r = rename(c, "light", "LIGHT")  # a change of case alone is a rename
        assert r.status_code == 200, r.text
        assert r.json() == {"id": "light", "name": "LIGHT", "used_by": 0}
        r = rename(c, "light", " Lamp\t")
        assert r.status_code == 200, r.text
        assert r.json() == {"id": "light", "name": "Lamp", "used_by": 0}
        assert kinds(c) == [{"id": "light", "name": "Lamp", "used_by": 0}]
        assert events == ["site"] * 3
        r = remove(c, "light")
        assert r.status_code == 204, r.text
        assert kinds(c) == []
        assert events == ["site"] * 4
        rows = [
            (a["actor"], a["target"], a["detail"])
            for action in ("device_kind.add", "device_kind.rename", "device_kind.remove")
            for a in audits(c, action)
        ]
        assert rows == [
            ("admin@example.com", "light", {"name": "Light"}),
            ("admin@example.com", "light", {"name": "LIGHT", "from": "Light"}),
            ("admin@example.com", "light", {"name": "Lamp", "from": "LIGHT"}),
            ("admin@example.com", "light", {"name": "Lamp", "designations_removed": 0}),
        ]


def test_ids_are_slugs_with_a_suffix_while_taken(settings: Settings) -> None:
    with stack(settings) as c:
        assert added(c, "Grow Light") == "grow-light"
        assert rename(c, "grow-light", "Lamp").status_code == 200  # the id stays
        assert added(c, "Grow light!") == "grow-light-2"
        assert added(c, "grow  light") == "grow-light-3"
        assert added(c, "***") == "kind"
        assert added(c, "!!!") == "kind-2"


def test_a_rename_shows_on_every_designation_of_the_kind(settings: Settings) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        designated(c, TH, light)
        assert rename(c, light, "Lamp").status_code == 200
        d = c.get(f"/api/v1/devices/{TH}").json()["designation"]
        assert d["device_kind"] == light
        assert kinds(c) == [{"id": light, "name": "Lamp", "used_by": 1}]


def test_removal_takes_a_designation_off_a_device_no_longer_listed(settings: Settings) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        designated(c, OUTDOOR, light)
        listed(c, [TH, PLUG])
        assert kinds(c) == [{"id": light, "name": "Light", "used_by": 0}]
        r = remove(c, light)
        assert r.status_code == 204, r.text
        assert stored_designation(c, OUTDOOR) is None
        (row,) = audits(c, "device_kind.remove")
        assert row["detail"] == {"name": "Light", "designations_removed": 1}
        listed(c, [TH, OUTDOOR, PLUG])
        assert c.get(f"/api/v1/devices/{OUTDOOR}").json()["designation"] is None


# ---------------------------------------------------------------- refusals (criterion 4)
@pytest.mark.parametrize(
    ("headers", "status"),
    [pytest.param(VIEWER, 403, id="viewer"), pytest.param(NOBODY, 401, id="anonymous")],
)
def test_a_write_without_the_admin_role_is_refused_before_the_body(
    settings: Settings, headers: dict[str, str], status: int
) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        for r in (
            c.post(URL, json={"nope": 1}, headers=headers),
            c.post(URL, json={"name": "Lamp"}, headers=headers),
            c.patch(f"{URL}/{light}", json={"name": 3}, headers=headers),
            c.patch(f"{URL}/{light}", json={"name": "Lamp"}, headers=headers),
            c.delete(f"{URL}/{light}", headers=headers),
        ):
            assert r.status_code == status, r.text
        assert kinds(c) == [{"id": light, "name": "Light", "used_by": 0}]


def test_reading_needs_an_identity(settings: Settings) -> None:
    with stack(settings) as c:
        assert c.get(URL, headers=NOBODY).status_code == 401


LENGTH = "name: must be 1 to 40 characters"
CONTROL = "name must not contain control characters"


@pytest.mark.parametrize(
    ("name", "detail"),
    [
        pytest.param("", LENGTH, id="empty"),
        pytest.param(" \t ", LENGTH, id="blank"),
        pytest.param("x" * 41, LENGTH, id="41-characters"),
        pytest.param("x" * 61, LENGTH, id="61-characters"),
        pytest.param("Li\x07ght", CONTROL, id="control-character"),
    ],
)
def test_a_name_is_refused(settings: Settings, name: str, detail: str) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        problem(add(c, name), 422, detail)
        problem(rename(c, light, name), 422, detail)
        assert kinds(c) == [{"id": light, "name": "Light", "used_by": 0}]


def test_forty_characters_are_taken(settings: Settings) -> None:
    with stack(settings) as c:
        assert add(c, " " + "x" * 40 + " ").status_code == 201


def test_a_repeated_name_ignoring_case_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        lamp = added(c, "Lamp")
        problem(add(c, " light "), 409, "a kind named Light exists")
        problem(rename(c, lamp, "LIGHT"), 409, "a kind named Light exists")
        assert [k["name"] for k in kinds(c)] == ["Lamp", "Light"]
        assert rename(c, light, "light").status_code == 200


def test_the_101st_kind_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        for n in range(100):
            assert add(c, f"Kind {n}").status_code == 201
        problem(add(c, "One more"), 409, "at most 100 kinds")
        assert len(kinds(c)) == 100


def test_removing_a_kind_in_use_names_the_listed_devices(settings: Settings) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        designated(c, OUTDOOR, light)
        designated(c, TH, light)
        designated(c, PLUG, light, "Pump", "power")
        problem(
            remove(c, light),
            409,
            "Light is the kind of Greenhouse sensor, greenhouse_plug, Outdoor: remove their "
            "designation first",
        )
        listed(c, [TH])
        problem(
            remove(c, light),
            409,
            "Light is the kind of Greenhouse sensor: remove their designation first",
        )
        assert [k["id"] for k in kinds(c)] == [light]


def test_an_unknown_id_is_not_found(settings: Settings) -> None:
    with stack(settings) as c:
        added(c, "Light")
        problem(rename(c, "lamp", "Lamp"), 404, "no such kind")
        problem(remove(c, "lamp"), 404, "no such kind")


def test_writes_are_refused_while_device_settings_are_in_the_config_file(
    settings: Settings,
) -> None:
    with stack(settings, switched=False) as c:
        problem(add(c, "Light"), 409, CONFIG_MODE)
        problem(rename(c, "light", "Lamp"), 409, CONFIG_MODE)
        problem(remove(c, "light"), 409, CONFIG_MODE)
        assert kinds(c) == []


# ---------------------------------------------------------------- designations (Behavior 14)
def test_a_kinded_designation_is_saved_and_read_with_its_kind(settings: Settings) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        r = designate(c, TH, kinded(light))
        assert r.status_code == 200, r.text
        assert r.json()["designation"] == kinded(light)
        assert c.get(f"/api/v1/devices/{TH}").json()["designation"] == kinded(light)
        assert stored_designation(c, TH) == kinded(light)


def test_device_kind_on_a_type_that_is_not_kinded_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        light = added(c, "Light")
        d = {"kind": "probe_type", "name": "Mark", "property": "power", "device_kind": light}
        r = designate(c, PLUG, d)
        assert r.status_code == 422, r.text
        assert [(e["loc"], e["msg"]) for e in r.json()["errors"]] == [
            (["body", "designation", "device_kind"], "only a kind made in Sensable takes one")
        ]


def test_a_kinded_designation_without_device_kind_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        added(c, "Light")
        d = {k: v for k, v in kinded("light").items() if k != "device_kind"}
        r = designate(c, TH, d)
        assert r.status_code == 422, r.text
        assert [(e["loc"], e["type"]) for e in r.json()["errors"]] == [
            (["body", "designation", "device_kind"], "missing")
        ]


def test_a_kinded_designation_naming_no_kind_is_refused_after_the_types_check(
    settings: Settings,
) -> None:
    with stack(settings) as c:
        added(c, "Light")
        problem(designate(c, TH, kinded("lamp")), 422, "designation.device_kind: no such kind")
        r = designate(c, TH, kinded("lamp", prop="nope"))
        assert r.status_code == 422 and r.json()["detail"].startswith("designation.property:")
        assert c.get(f"/api/v1/devices/{TH}").json()["designation"] is None


# ---------------------------------------------------------------- the contract
def test_installed_refuses_a_kinded_type_whose_models_lack_device_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    designation_kind.installed.cache_clear()
    try:
        monkeypatch.setattr(designation_kind, "discover", lambda *a, **k: [PROBE_KINDED])
        assert designation_kind.installed() == [PROBE_KINDED]
        designation_kind.installed.cache_clear()
        unkinded = replace(PROBE_TYPE, kinded=True)
        monkeypatch.setattr(designation_kind, "discover", lambda *a, **k: [unkinded])
        with pytest.raises(DiscoveryError, match=r"probe_type.*device_kind"):
            designation_kind.installed()
    finally:
        designation_kind.installed.cache_clear()


# ---------------------------------------------------------------- the config file (Behavior 17)
def test_a_kinded_designation_in_the_config_file_is_refused() -> None:
    plug = {"location": "greenhouse", "designation": kinded("light", "Pump", "power")}
    with pytest.raises(ValidationError) as exc:
        config(devices={"greenhouse_plug": plug})
    assert [".".join(map(str, e["loc"])) + ": " + e["msg"] for e in exc.value.errors()] == [
        "devices.greenhouse_plug.designation.kind: a kind made in Sensable cannot be set in the "
        "config file"
    ]


def test_the_config_schema_leaves_kinded_types_out() -> None:
    schema = site_config_schema([PROBE], TYPES)
    assert "ProbeType" in schema["$defs"]
    assert "ProbeKinded" not in schema["$defs"]
    place = schema["$defs"]["DeviceOverride"]["properties"]["designation"]
    assert place["anyOf"][0] == {"oneOf": [{"$ref": "#/$defs/ProbeType"}]}
    only = site_config_schema([PROBE], [PROBE_KINDED])
    assert "ProbeKinded" not in only["$defs"]
    assert only["$defs"]["DeviceOverride"]["properties"]["designation"]["type"] == "null"
