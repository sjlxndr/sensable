# SPDX-License-Identifier: Apache-2.0
"""The panel core with kinds it is handed (docs/specs/kind-add-ons.md), through the throwaway
``probe`` and ``probe_other`` kinds and the ``probe_type`` designation type."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated, Any

import pytest
import sqlalchemy as sa
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.panels.kind import this_panel
from sensable.storage.tables import audit_log

from .conftest import HeaderVerifier, site_config
from .kinds import PROBE, PROBE_OTHER, PROBE_TYPE
from .transports import ID, TRANSPORTS, devices

H = {"X-Requested-With": "sensable"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
TH = ID["greenhouse_th"]
OUTDOOR = ID["outdoor_th"]
PLUG = ID["greenhouse_plug"]
NOW = datetime(2026, 3, 2, 22, tzinfo=UTC)

KINDS = [PROBE, PROBE_OTHER]
TYPES = [PROBE_TYPE]
INSTALLED = "Input should be one of the installed panel kinds: 'probe', 'probe_other'"
TYPE_INSTALLED = "Input should be one of the installed designation types: 'probe_type'"
MARK: dict[str, Any] = {"kind": "probe_type", "name": "Mark", "property": "power"}
TEMPS: dict[str, Any] = {
    "kind": "probe",
    "id": "temps",
    "location": "greenhouse",
    "title": "Temperatures",
    "settings": {
        "lines": [
            {"device": "greenhouse_th", "property": "temperature"},
            {"device": "outdoor_th", "property": "temperature"},
        ],
        "shade": ["greenhouse_plug"],
    },
}
NOTE: dict[str, Any] = {
    "kind": "probe_other",
    "id": "note",
    "location": "greenhouse",
    "title": "Note",
    "settings": {"note": "hello"},
}


def config(
    panels: list[dict[str, Any]] | None = None,
    devices: dict[str, Any] | None = None,
    kinds: list[Any] = KINDS,
    types: list[Any] = TYPES,
) -> SiteConfig:
    base: dict[str, Any] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        "greenhouse_plug": {"location": "greenhouse", "designation": MARK},
    }
    base.update(devices or {})
    return site_config(
        kinds=kinds, types=types, devices=base, panels=[TEMPS] if panels is None else panels
    )


@contextmanager
def stack(
    settings: Settings,
    cfg: SiteConfig | None = None,
    kinds: list[Any] = KINDS,
    types: list[Any] = TYPES,
) -> Iterator[TestClient]:
    app = create_app(
        settings,
        cfg or config(kinds=kinds, types=types),
        kinds=kinds,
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
def now(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[datetime]]:
    box = [NOW]
    monkeypatch.setattr("sensable.panels.kind.utcnow", lambda: box[0])
    yield box


def switch(c: TestClient) -> Any:
    return c.post("/api/v1/device-settings/import", headers=H)


def preview(c: TestClient) -> Any:
    return c.get("/api/v1/device-settings/import")


def listing(c: TestClient, headers: dict[str, str] | None = None) -> Any:
    r = c.get("/api/v1/panels", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def by_id(c: TestClient, headers: dict[str, str] | None = None) -> dict[str, Any]:
    return {p["id"]: p for p in listing(c, headers)}


def body(**over: Any) -> dict[str, Any]:
    return {
        "kind": "probe",
        "location_id": "greenhouse",
        "title": "Probe",
        "settings": {"lines": [{"device": TH, "property": "temperature"}]},
        **over,
    }


def add(c: TestClient, b: Any, headers: dict[str, str] = H) -> Any:
    return c.post("/api/v1/panels", json=b, headers=headers)


def put(c: TestClient, pid: str, b: Any, headers: dict[str, str] = H) -> Any:
    return c.put(f"/api/v1/panels/{pid}", json=b, headers=headers)


def patch(c: TestClient, dev: str, b: Any, headers: dict[str, str] = H) -> Any:
    return c.patch(f"/api/v1/devices/{dev}/settings", json=b, headers=headers)


def errors(r: Any) -> list[tuple[list[Any], str, str]]:
    assert r.status_code == 422, r.text
    return [(e["loc"], e["type"], e["msg"]) for e in r.json()["errors"]]


# ---------------------------------------------------------------- a kind plugs in (criterion 4)
def test_a_probe_panel_goes_through_every_route(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        listed = by_id(c)["temps"]
        assert listed["kind"] == "probe" and listed["installed"] is True
        assert listed["available"] is True and listed["placed"] is True
        assert listed["settings"] == {
            "lines": [
                {"device": TH, "property": "temperature", "available": True},
                {"device": OUTDOOR, "property": "temperature", "available": True},
            ],
            "shade": [{"device": PLUG, "name": "Mark", "available": True}],
        }
        assert switch(c).status_code == 200
        r = add(c, body())
        assert r.status_code == 201, r.text
        pid = r.json()["id"]
        assert pid == "probe" and r.json()["installed"] is True
        assert c.get(f"/api/v1/panels/{pid}").json()["settings"]["lines"] == [
            {"device": TH, "property": "temperature", "available": True}
        ]
        (e,) = errors(put(c, pid, body()))
        assert (e[0], e[1]) == (["body", "kind"], "extra_forbidden")
        b = {k: v for k, v in body(title="Moved", location_id="porch").items() if k != "kind"}
        r = put(c, pid, b)
        assert r.status_code == 200, r.text
        assert (r.json()["title"], r.json()["location_id"]) == ("Moved", "porch")
        r = c.put("/api/v1/locations/greenhouse/panel-order", json={"ids": ["temps"]}, headers=H)
        assert r.status_code == 204, r.text
        r = c.get("/api/v1/panels/temps/probe")
        assert r.status_code == 200, r.text
        assert r.json() == {
            "panel_id": "temps",
            "now": NOW.isoformat(),
            "lines": [TH, OUTDOOR],
            "shade": [{"device_id": PLUG, "name": "Mark", "periods": 1}],
        }
        assert c.delete(f"/api/v1/panels/{pid}", headers=H).status_code == 204
        assert pid not in by_id(c)


def test_the_switch_copies_a_config_probe_panel(settings: Settings) -> None:
    lines = [*TEMPS["settings"]["lines"], {"device": "gone", "property": "temperature"}]
    cfg = config(panels=[{**TEMPS, "settings": {**TEMPS["settings"], "lines": lines}}])
    with stack(settings, cfg) as c:
        b = preview(c).json()
        assert (b["panels"], b["unresolved"], b["invalid"]) == (1, [], [])
        assert b["unresolved_optional"] == ["panels.temps.settings.lines.2.device"]
        assert switch(c).status_code == 200
        assert [x["device"] for x in by_id(c)["temps"]["settings"]["lines"]] == [TH, OUTDOOR]


def test_a_config_probe_panel_with_no_known_device_is_unresolved(settings: Settings) -> None:
    gone = {"lines": [{"device": "gone", "property": "temperature"}], "shade": []}
    with stack(settings, config(panels=[{**TEMPS, "settings": gone}])) as c:
        b = preview(c).json()
        assert (b["panels"], b["unresolved"]) == (0, ["panels.temps.settings.lines"])


def test_the_rename_warning_takes_its_paths_from_the_kind(settings: Settings) -> None:
    with stack(settings) as c:
        refs = c.get(f"/api/v1/devices/{PLUG}/name").json()["name_refs"]
        assert refs == ["devices.greenhouse_plug", "panels.temps.settings.shade.0"]
        refs = c.get(f"/api/v1/devices/{OUTDOOR}/name").json()["name_refs"]
        assert "panels.temps.settings.lines.1.device" in refs


def test_another_kinds_panel_is_not_found_on_a_kinds_route(settings: Settings) -> None:
    with stack(settings, config(panels=[TEMPS, NOTE])) as c:
        r = c.get("/api/v1/panels/note/probe")
        assert r.status_code == 404 and r.json()["detail"] == "panel not found"
        r = c.get("/api/v1/panels/nope/probe")
        assert r.status_code == 404 and r.json()["detail"] == "panel not found"


def same_path_router() -> APIRouter:
    router = APIRouter()

    @router.get("/same")
    async def same(p: Annotated[Any, Depends(this_panel)]) -> dict[str, str]:
        return {"panel": p.id, "kind": p.kind}

    return router


def test_two_kinds_with_the_same_route_path_each_answer_for_their_own_panels(
    settings: Settings,
) -> None:
    kinds = [
        replace(PROBE, router=same_path_router()),
        replace(PROBE_OTHER, router=same_path_router()),
    ]
    with stack(settings, config(panels=[TEMPS, NOTE]), kinds=kinds) as c:
        r = c.get("/api/v1/panels/temps/probe/same")
        assert r.status_code == 200 and r.json() == {"panel": "temps", "kind": "probe"}, r.text
        r = c.get("/api/v1/panels/note/probe_other/same")
        assert r.status_code == 200 and r.json() == {"panel": "note", "kind": "probe_other"}, r.text
        for path in ("/api/v1/panels/note/probe/same", "/api/v1/panels/temps/probe_other/same"):
            r = c.get(path)
            assert r.status_code == 404 and r.json()["detail"] == "panel not found", path


def test_a_probe_type_designation_goes_through_patch_responses_and_the_switch(
    settings: Settings,
) -> None:
    with stack(settings) as c:
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] == MARK
        b = preview(c).json()
        assert (b["devices"], b["invalid"]) == (3, [])  # the plug, and two labelled sensors
        assert switch(c).status_code == 200
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] == MARK
        d = {"kind": "probe_type", "name": "  Sensor ", "property": "temperature"}
        r = patch(c, TH, {"designation": d})
        assert r.status_code == 200, r.text
        assert r.json()["designation"] == d
        r = patch(c, TH, {"designation": {**d, "property": "nope"}})
        assert r.status_code == 422
        assert r.json()["detail"].startswith("designation.property: 'nope'")


def test_the_switch_refuses_what_the_type_refuses(settings: Settings) -> None:
    cfg = config(devices={"greenhouse_plug": {"designation": {**MARK, "property": "nope"}}})
    with stack(settings, cfg) as c:
        b = preview(c).json()
        assert [x.split(":")[0] for x in b["invalid"]] == [
            "devices.greenhouse_plug.designation.property"
        ]


def test_create_app_refuses_a_config_holding_a_kind_it_was_not_given(
    settings: Settings,
) -> None:
    with pytest.raises(ValueError, match="probe_other"):
        create_app(
            settings,
            config(panels=[TEMPS, NOTE]),
            kinds=[PROBE],
            types=TYPES,
            transports=TRANSPORTS,
        )
    with pytest.raises(ValueError, match="probe_type"):
        create_app(settings, config(), kinds=KINDS, types=[], transports=TRANSPORTS)


# ---------------------------------------------------------------- validation (criterion 5)
@pytest.mark.parametrize(
    ("kind", "typ", "msg"),
    [
        (None, "missing", "Field required"),
        (3, "string_type", "Input should be a valid string"),
        ("nope", "literal_error", INSTALLED),
    ],
)
def test_a_bad_kind_answers_alone(settings: Settings, kind: Any, typ: str, msg: str) -> None:
    b = body(settings={"lines": "x"})
    if kind is None:
        del b["kind"]
    else:
        b["kind"] = kind
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert errors(add(c, b)) == [(["body", "kind"], typ, msg)]


@pytest.mark.parametrize(
    ("kind", "typ", "msg"),
    [
        (None, "missing", "Field required"),
        (3, "string_type", "Input should be a valid string"),
        ("nope", "literal_error", TYPE_INSTALLED),
    ],
)
def test_a_bad_designation_kind_answers_alone(
    settings: Settings, kind: Any, typ: str, msg: str
) -> None:
    d: dict[str, Any] = {"name": 3, "property": "power"}
    if kind is not None:
        d["kind"] = kind
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert errors(patch(c, PLUG, {"designation": d})) == [
            (["body", "designation", "kind"], typ, msg)
        ]


def test_who_may_not_write_learns_nothing_from_a_malformed_body(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert add(c, {"kind": "nope"}, headers=VIEWER).status_code == 403
        assert patch(c, PLUG, {"designation": {"kind": "nope"}}, VIEWER).status_code == 403
        assert put(c, "temps", {"settings": 3}, headers=VIEWER).status_code == 403
        anon = {"X-Test-User": ""}
        assert add(c, {"kind": "nope"}, headers={**H, **anon}).status_code == 401


def test_common_and_settings_errors_answer_together(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        b = body(title=3, settings={"lines": [{"device": TH}], "extra": 1})
        assert errors(add(c, b)) == [
            (["body", "title"], "string_type", "Input should be a valid string"),
            (["body", "settings", "lines", 0, "property"], "missing", "Field required"),
            (["body", "settings", "extra"], "extra_forbidden", "Extra inputs are not permitted"),
        ]
        attrs = "Input should be a valid dictionary or object to extract fields from"
        assert errors(add(c, body(settings="x"))) == [
            (["body", "settings"], "model_attributes_type", attrs)
        ]
        assert errors(add(c, [body()])) == [(["body"], "model_attributes_type", attrs)]
        missing = {k: v for k, v in body().items() if k != "settings"}
        assert errors(add(c, missing)) == [(["body", "settings"], "missing", "Field required")]


def test_hidden_and_designation_errors_answer_together(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        r = patch(c, PLUG, {"hidden": "x", "designation": {**MARK, "name": 3}})
        assert errors(r) == [
            (
                ["body", "hidden"],
                "bool_parsing",
                "Input should be a valid boolean, unable to interpret input",
            ),
            (["body", "designation", "name"], "string_type", "Input should be a valid string"),
        ]
        attrs = "Input should be a valid dictionary or object to extract fields from"
        assert errors(patch(c, PLUG, {"designation": "x"})) == [
            (["body", "designation"], "model_attributes_type", attrs)
        ]


@pytest.mark.parametrize("route", ["post", "patch", "put"])
def test_bodies_that_are_not_objects_answer_as_today(settings: Settings, route: str) -> None:
    url = {
        "post": "/api/v1/panels",
        "patch": f"/api/v1/devices/{PLUG}/settings",
        "put": "/api/v1/panels/temps",
    }[route]
    attrs = "Input should be a valid dictionary or object to extract fields from"
    json_h = {**H, "Content-Type": "application/json"}
    with stack(settings) as c:
        assert switch(c).status_code == 200
        send = getattr(c, route)
        (e,) = errors(send(url, content=b"{", headers=json_h))
        assert (e[0][0], e[1]) == ("body", "json_invalid")
        assert errors(send(url, content=b"", headers=json_h)) == [
            (["body"], "missing", "Field required")
        ]
        assert errors(send(url, content=b"null", headers=json_h)) == [
            (["body"], "model_attributes_type", attrs)
        ]
        text_h = {**H, "Content-Type": "text/plain"}
        assert errors(send(url, content=b"{}", headers=text_h)) == [
            (["body"], "model_attributes_type", attrs)
        ]


def test_post_answers_422_before_the_config_mode_409(settings: Settings) -> None:
    with stack(settings) as c:
        assert add(c, body(kind="nope")).status_code == 422
        assert add(c, body()).status_code == 409


def test_put_checks_in_order(settings: Settings) -> None:
    good = {"location_id": "greenhouse", "title": "T", "settings": TEMPS["settings"]}
    bad_settings = {**good, "settings": {"lines": []}}
    with stack(settings, config(panels=[TEMPS, NOTE])) as c:
        assert errors(put(c, "nope", {**bad_settings, "title": 3})) == [
            (["body", "title"], "string_type", "Input should be a valid string")
        ]
        r = put(c, "nope", bad_settings)
        assert r.status_code == 409 and "switch with POST" in r.json()["detail"]
        assert switch(c).status_code == 200
        assert put(c, "nope", bad_settings).status_code == 404
        (e,) = errors(put(c, "temps", bad_settings))
        assert (e[0], e[1]) == (["body", "settings", "lines"], "too_short")
    with stack(settings, config(panels=[TEMPS]), kinds=[PROBE]) as c:
        r = put(c, "note", bad_settings)
        assert r.status_code == 409
        assert r.json()["detail"] == "This panel's kind, `probe_other`, is not installed."


def test_the_config_file_answers_the_same_texts() -> None:
    def errs(**kw: Any) -> list[tuple[Any, str, str]]:
        with pytest.raises(ValidationError) as e:
            config(**kw)
        return [(x["loc"], x["type"], x["msg"]) for x in e.value.errors()]

    assert errs(panels=[{**TEMPS, "kind": "nope"}]) == [
        (("panels", 0, "kind"), "literal_error", INSTALLED)
    ]
    (e,) = errs(panels=[{**TEMPS, "settings": {"lines": []}}])
    assert (e[0], e[1]) == (("panels", 0, "settings", "lines"), "too_short")
    designated = {"greenhouse_plug": {"designation": {**MARK, "kind": "nope"}}}
    assert errs(devices=designated) == [
        (("devices", "greenhouse_plug", "designation", "kind"), "literal_error", TYPE_INSTALLED)
    ]


# ---------------------------------------------------------------- not installed (criterion 7)
def test_a_stored_panel_of_a_kind_not_installed(settings: Settings) -> None:
    with stack(settings, config(panels=[TEMPS, NOTE])) as c:
        assert switch(c).status_code == 200
    with stack(settings, kinds=[PROBE]) as c:
        for who in (None, VIEWER):
            note = by_id(c, who)["note"]
            assert note == {
                "kind": "probe_other",
                "id": "note",
                "location_id": "greenhouse",
                "title": "Note",
                "installed": False,
                "available": False,
                "placed": True,
                "settings": None,
            }
        assert by_id(c)["temps"]["installed"] is True
        assert c.get("/api/v1/panels/note").json()["installed"] is False
        order = {"ids": ["note", "temps"]}
        r = c.put("/api/v1/locations/greenhouse/panel-order", json=order, headers=H)
        assert r.status_code == 204, r.text
        assert add(c, body()).status_code == 201
        assert put(c, "temps", {k: v for k, v in body().items() if k != "kind"}).status_code == 200
        assert c.delete("/api/v1/locations/greenhouse", headers=H).status_code == 409
    with stack(settings) as c:
        note = by_id(c)["note"]
        assert (note["installed"], note["settings"]) == (True, {"note": "hello"})
    with stack(settings, kinds=[PROBE]) as c:
        assert c.delete("/api/v1/panels/note", headers=H).status_code == 204
        assert "note" not in by_id(c)


def test_a_panel_of_a_kind_not_installed_counts_toward_the_limit(settings: Settings) -> None:
    notes = [{**NOTE, "id": f"note-{n}"} for n in range(19)]
    with stack(settings, config(panels=[TEMPS, *notes])) as c:
        assert switch(c).status_code == 200
    with stack(settings, kinds=[PROBE]) as c:
        r = add(c, body())
        assert r.status_code == 422 and "at most 20 panels" in r.json()["detail"]


def test_config_validation_fails_for_a_kind_or_type_not_given() -> None:
    with pytest.raises(ValidationError, match="probe_other"):
        config(panels=[NOTE], kinds=[PROBE])
    with pytest.raises(ValidationError, match="No designation type is installed"):
        config(types=[])


def test_a_stored_designation_of_a_type_not_installed(settings: Settings) -> None:
    untyped = config(devices={"greenhouse_plug": {"location": "greenhouse"}}, types=[])
    with stack(settings) as c:
        assert switch(c).status_code == 200
    with stack(settings, untyped, types=[]) as c:
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] is None
        shade = by_id(c)["temps"]["settings"]["shade"]
        assert shade == [{"device": PLUG, "name": None, "available": False}]
        r = patch(c, PLUG, {"hidden": False, "stale_after": "1h"})
        assert r.status_code == 200 and r.json()["designation"] is None
    with stack(settings) as c:
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] == MARK
    with stack(settings, untyped, types=[]) as c:
        assert patch(c, PLUG, {"designation": None}).status_code == 200
    with stack(settings) as c:
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] is None
        assert patch(c, PLUG, {"designation": MARK}).status_code == 200
        assert c.get(f"/api/v1/devices/{PLUG}").json()["designation"] == MARK


# ---------------------------------------------------------------- no kind installed (criterion 8)
def test_with_no_kind_installed_the_app_answers(settings: Settings) -> None:
    cfg = config(panels=[], devices={"greenhouse_plug": {}}, kinds=[], types=[])
    with stack(settings, cfg, kinds=[], types=[]) as c:
        assert listing(c) == []
        assert switch(c).status_code == 200
        assert errors(add(c, body())) == [
            (["body", "kind"], "literal_error", "No panel kind is installed")
        ]
        assert errors(patch(c, PLUG, {"designation": MARK})) == [
            (["body", "designation", "kind"], "literal_error", "No designation type is installed")
        ]


# ---------------------------------------------------------------- viewers (criterion 12)
def test_a_viewer_reads_no_unavailable_settings_or_entries(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert patch(c, OUTDOOR, {"hidden": True}).status_code == 200
        shown = by_id(c, VIEWER)["temps"]["settings"]
        assert [x["device"] for x in shown["lines"]] == [TH]
        assert patch(c, TH, {"hidden": True}).status_code == 200
        temps = by_id(c, VIEWER)["temps"]
        assert (temps["available"], temps["settings"]) == (False, None)
        assert by_id(c)["temps"]["settings"] is not None


def test_a_kind_route_needs_an_identity_and_an_installed_panel_of_its_kind(
    settings: Settings,
) -> None:
    with stack(settings, config(panels=[TEMPS, NOTE])) as c:
        assert switch(c).status_code == 200
        # The probe's route declares no identity of its own: these are core's.
        r = c.get("/api/v1/panels/temps/probe", headers={"X-Test-User": ""})
        assert r.status_code == 401
        r = c.get("/api/v1/panels/temps/probe", headers={"X-Test-User": "nobody@example.com"})
        assert r.status_code == 403
        assert c.get("/api/v1/panels/temps/probe", headers=VIEWER).status_code == 200
        assert c.get("/api/v1/panels/note/probe", headers=VIEWER).status_code == 404
        assert c.get("/api/v1/panels/nothing/probe", headers=VIEWER).status_code == 404
    with stack(settings, kinds=[PROBE]) as c:  # note's kind, probe_other, is not installed
        assert c.get("/api/v1/panels/note/probe", headers=VIEWER).status_code == 404
    with stack(settings, config(panels=[], kinds=[PROBE_OTHER]), kinds=[PROBE_OTHER]) as c:
        assert c.get("/api/v1/panels/temps/probe", headers=VIEWER).status_code == 404


# ---------------------------------------------------------------- home panels (home-panels.md)
HOME: dict[str, Any] = {**TEMPS, "id": "compare", "location": None, "title": "Compare"}
HOME_ORDER = "/api/v1/panel-order"


def audits(c: TestClient, action: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with c.app.state.svc.storage.engine.connect() as conn:  # type: ignore[attr-defined]
            q = sa.select(audit_log).where(audit_log.c.action == action).order_by(audit_log.c.id)
            return [dict(r) for r in (await conn.execute(q)).mappings().all()]

    return c.portal.call(go)  # type: ignore[union-attr]


def home_body(**over: Any) -> dict[str, Any]:
    return body(location_id=None, **over)


def test_a_config_panel_with_a_null_location_is_a_home_panel_listed_first(
    settings: Settings,
) -> None:
    gone = {**NOTE, "id": "gone", "location": "barn"}
    with stack(settings, config(panels=[TEMPS, gone, HOME])) as c:
        listed = listing(c)
        assert [p["id"] for p in listed] == ["compare", "temps", "gone"]
        home = listed[0]
        assert (home["location_id"], home["placed"], home["available"]) == (None, True, True)
        assert by_id(c)["gone"]["placed"] is False


def test_a_config_panel_with_no_location_key_is_refused() -> None:
    with pytest.raises(ValidationError) as e:
        config(panels=[{k: v for k, v in TEMPS.items() if k != "location"}])
    assert [(x["loc"], x["type"]) for x in e.value.errors()] == [
        (("panels", 0, "location"), "missing")
    ]


def test_a_home_panel_is_never_in_the_unplaced_start_warning(
    settings: Settings, caplog: Any
) -> None:
    gone = {**NOTE, "id": "gone", "location": "barn"}
    with caplog.at_level(logging.WARNING), stack(settings, config(panels=[HOME, gone])):
        pass
    # Unresolved references have their own warning (sensable.config_refs).
    msgs = [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING and r.name != "sensable.config_refs"
    ]
    assert any("gone" in m and "barn" in m for m in msgs), msgs
    assert not any("compare" in m for m in msgs), msgs


def test_home_panels_are_added_moved_and_ordered(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        r = add(c, home_body(title="One"))
        assert r.status_code == 201, r.text
        assert (r.json()["location_id"], r.json()["placed"]) == (None, True)
        assert add(c, home_body(title="Two")).status_code == 201
        assert [p["id"] for p in listing(c)] == ["one", "two", "temps"]
        # temps moves to the end of the home page, then back to the end of the greenhouse.
        moved = {k: v for k, v in home_body(title="Temperatures").items() if k != "kind"}
        moved["settings"] = TEMPS_IN
        r = put(c, "temps", moved)
        assert r.status_code == 200, r.text
        assert [p["id"] for p in listing(c)] == ["one", "two", "temps"]
        assert by_id(c)["temps"]["location_id"] is None
        r = c.put(HOME_ORDER, json={"ids": ["temps", "two", "one"]}, headers=H)
        assert r.status_code == 204, r.text
        assert [p["id"] for p in listing(c)] == ["temps", "two", "one"]
        (row,) = audits(c, "panel.order")
        assert (row["target"], row["detail"]) == (None, {"ids": ["temps", "two", "one"]})
        r = put(c, "temps", {**moved, "location_id": "greenhouse"})
        assert r.status_code == 200, r.text
        assert [p["id"] for p in listing(c)] == ["two", "one", "temps"]
        assert by_id(c)["temps"]["location_id"] == "greenhouse"
    with stack(settings) as c:  # stored as written
        assert [p["id"] for p in listing(c)] == ["two", "one", "temps"]


TEMPS_IN: dict[str, Any] = {
    "lines": [
        {"device": TH, "property": "temperature"},
        {"device": OUTDOOR, "property": "temperature"},
    ],
    "shade": [PLUG],
}


def test_a_21st_home_panel_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        for n in range(20):
            assert add(c, home_body(title=f"P{n}")).status_code == 201
        r = add(c, home_body(title="P20"))
        assert r.status_code == 422, r.text
        assert r.json()["detail"].startswith("location_id:")
        moved = {k: v for k, v in home_body(title="Temperatures").items() if k != "kind"}
        r = put(c, "temps", {**moved, "settings": TEMPS_IN})
        assert r.status_code == 422 and r.json()["detail"].startswith("location_id:")


def test_a_body_with_no_location_id_is_refused(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        b = {k: v for k, v in body().items() if k != "location_id"}
        (e,) = errors(add(c, b))
        assert (e[0], e[1]) == (["body", "location_id"], "missing")
        pb = {k: v for k, v in b.items() if k != "kind"}
        (e,) = errors(put(c, "temps", pb))
        assert (e[0], e[1]) == (["body", "location_id"], "missing")
        assert by_id(c)["temps"]["location_id"] == "greenhouse"


def test_home_order_refusals(settings: Settings) -> None:
    with stack(settings, config(panels=[TEMPS, HOME])) as c:
        order = {"ids": ["compare"]}
        assert c.put(HOME_ORDER, json=order, headers=H).status_code == 409
        assert switch(c).status_code == 200
        r = c.put(HOME_ORDER, json=order, headers={**H, "X-Test-User": ""})
        assert r.status_code == 401
        for who in (VIEWER, {**H, "X-Test-User": "op@example.com"}):
            assert c.put(HOME_ORDER, json=order, headers=who).status_code == 403
        assert c.put(HOME_ORDER, json=order).status_code == 403  # no CSRF header
        for ids in ([], ["compare", "compare"], ["temps"], ["compare", "temps"]):
            r = c.put(HOME_ORDER, json={"ids": ids}, headers=H)
            assert r.status_code == 422, (ids, r.text)
        r = c.put(HOME_ORDER, json={**order, "extra": 1}, headers=H)
        assert r.status_code == 422
        assert c.put(HOME_ORDER, json=order, headers=H).status_code == 204
        assert len(audits(c, "panel.order")) == 1


def test_a_viewer_reads_no_settings_of_an_unavailable_home_panel(settings: Settings) -> None:
    with stack(settings, config(panels=[HOME])) as c:
        assert switch(c).status_code == 200
        for dev in (TH, OUTDOOR):
            assert patch(c, dev, {"hidden": True}).status_code == 200
        home = by_id(c, VIEWER)["compare"]
        assert (home["available"], home["settings"]) == (False, None)
        assert by_id(c)["compare"]["settings"] is not None


def test_the_switch_copies_home_panels_and_refuses_more_than_20(settings: Settings) -> None:
    many = [{**HOME, "id": f"h{n}", "title": f"H{n}"} for n in range(21)]
    with stack(settings, config(panels=many)) as c:
        invalid = preview(c).json()["invalid"]
        assert [x.split(":")[0] for x in invalid] == [f"panels.h{n}.location" for n in range(21)]
        assert switch(c).status_code == 422
    with stack(settings, config(panels=[TEMPS, HOME])) as c:
        assert switch(c).status_code == 200
        assert by_id(c)["compare"]["location_id"] is None
