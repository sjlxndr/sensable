# SPDX-License-Identifier: Apache-2.0
"""The config's JSON Schema and the OpenAPI document with the kinds they are generated with
(docs/specs/kind-add-ons.md, "Validation", criteria 8 and 16), through the throwaway kinds."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from sensable.api.app import create_app
from sensable.config import Settings, site_config_schema

from .conftest import HeaderVerifier, site_config
from .kinds import PROBE, PROBE_OTHER, PROBE_TYPE
from .transports import TRANSPORTS

SETS = {
    "none": ([], []),
    "one": ([PROBE], [PROBE_TYPE]),
    "two": ([PROBE, PROBE_OTHER], [PROBE_TYPE]),
}
MARK = {"kind": "probe_type", "name": "Mark", "property": "power"}
PROBE_SETTINGS = {"lines": [{"device": "0xa4c1380000000001", "property": "temperature"}]}


def openapi(kinds: list[Any], types: list[Any]) -> dict[str, Any]:
    settings = Settings(
        database_url="sqlite+aiosqlite://", static_dir=None, public_url="https://sensable.test"
    )
    cfg = site_config(kinds=kinds, types=types)
    app = create_app(
        settings,
        cfg,
        kinds=kinds,
        types=types,
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    return app.openapi()


def walk(node: Any) -> Iterator[Any]:
    yield node
    if isinstance(node, dict):
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def refs_of(doc: dict[str, Any]) -> list[str]:
    return [n["$ref"] for n in walk(doc) if isinstance(n, dict) and "$ref" in n]


def resolves(doc: dict[str, Any], ref: str) -> bool:
    node: Any = doc
    for part in ref.removeprefix("#/").split("/"):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def component(doc: dict[str, Any], name: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": f"#/components/schemas/{name}", "components": doc["components"]}
    )


def prop(doc: dict[str, Any], name: str, field: str) -> Draft202012Validator:
    schema = doc["components"]["schemas"][name]["properties"][field]
    return Draft202012Validator({**schema, "components": doc["components"]})


@pytest.mark.parametrize("which", list(SETS))
def test_generated_schemas_are_valid_and_complete(which: str) -> None:
    kinds, types = SETS[which]
    doc = openapi(kinds, types)
    cfg = site_config_schema(kinds, types)
    for d in (doc, cfg):
        for n in walk(d):
            if isinstance(n, dict):
                assert n.get("oneOf", [None]) != [] and n.get("anyOf", [None]) != []
        assert [r for r in refs_of(d) if not resolves(d, r)] == []
    Draft202012Validator.check_schema(cfg)
    for schema in doc["components"]["schemas"].values():
        Draft202012Validator.check_schema(schema)


def test_request_bodies_are_bare_refs() -> None:
    doc = openapi(*SETS["one"])
    bodies = {
        ("/api/v1/panels", "post"): "PanelIn",
        ("/api/v1/panels/{panel_id}", "put"): "PanelPutIn",
        ("/api/v1/devices/{device_id}/settings", "patch"): "DeviceSettingsIn",
    }
    for (path, method), name in bodies.items():
        body = doc["paths"][path][method]["requestBody"]
        assert body["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{name}"
        }


def test_a_probe_panel_validates_against_the_request_schemas() -> None:
    doc = openapi(*SETS["two"])
    panel = {"kind": "probe", "location_id": "porch", "title": "T", "settings": PROBE_SETTINGS}
    assert component(doc, "PanelIn").is_valid(panel)
    assert not component(doc, "PanelIn").is_valid({**panel, "settings": {"note": "x"}})
    assert not component(doc, "PanelIn").is_valid({**panel, "kind": "nope"})
    put = {k: v for k, v in panel.items() if k != "kind"}
    assert component(doc, "PanelPutIn").is_valid(put)
    assert component(doc, "PanelPutIn").is_valid({**put, "settings": {"note": "x"}})
    assert not component(doc, "PanelPutIn").is_valid({**put, "settings": {"x": 1}})


def test_a_probe_type_designation_and_null_validate_in_every_designation_place() -> None:
    doc = openapi(*SETS["one"])
    cfg = Draft202012Validator(site_config_schema(*SETS["one"]))
    places = [prop(doc, n, "designation") for n in ("DeviceSettingsIn", "DeviceOut")]
    places.append(prop(doc, "DeviceSettingsOut", "designation"))
    for v in places:
        assert v.is_valid(MARK) and v.is_valid(None)
        assert not v.is_valid({**MARK, "kind": "nope"})

    def site(d: Any) -> dict[str, Any]:
        return {"devices": {"plug": {"designation": d}}}

    assert cfg.is_valid(site(MARK)) and cfg.is_valid(site(None))
    assert not cfg.is_valid(site({**MARK, "kind": "nope"}))


def test_with_no_kind_every_panel_and_designation_place_refuses() -> None:
    doc = openapi(*SETS["none"])
    cfg = Draft202012Validator(site_config_schema(*SETS["none"]))
    panel = {"kind": "probe", "location_id": "porch", "title": "T", "settings": PROBE_SETTINGS}
    assert not component(doc, "PanelIn").is_valid(panel)
    put = {k: v for k, v in panel.items() if k != "kind"}
    assert not component(doc, "PanelPutIn").is_valid(put)
    out = {
        "kind": "probe",
        "id": "p",
        "location_id": "porch",
        "title": "T",
        "available": False,
        "placed": True,
        "installed": False,
        "settings": None,
    }
    assert component(doc, "PanelOut").is_valid(out)
    assert not component(doc, "PanelOut").is_valid({**out, "installed": True})
    v = prop(doc, "DeviceSettingsIn", "designation")
    assert v.is_valid(None) and not v.is_valid(MARK)
    config_panel = {"kind": "probe", "location": "porch", "title": "T", "settings": {}}
    assert not cfg.is_valid({"panels": [config_panel]})
    assert cfg.is_valid({"devices": {"plug": {"designation": None}}})
    assert not cfg.is_valid({"devices": {"plug": {"designation": MARK}}})


def test_a_listed_an_unavailable_and_an_uninstalled_panel_each_match_one_variant() -> None:
    doc = openapi(*SETS["two"])
    v = component(doc, "PanelOut")
    base = {"id": "p", "location_id": "porch", "title": "T", "placed": True}
    listed = {
        **base,
        "kind": "probe_other",
        "installed": True,
        "available": True,
        "settings": {"note": "x"},
    }
    assert v.is_valid(listed)
    assert v.is_valid({**listed, "available": False, "settings": None})
    assert v.is_valid({**listed, "kind": "gone", "installed": False, "settings": None})
    assert not v.is_valid({**listed, "kind": "probe"})
    assert not v.is_valid({**listed, "installed": False})
