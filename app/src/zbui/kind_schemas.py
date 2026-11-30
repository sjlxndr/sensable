# SPDX-License-Identifier: Apache-2.0
"""The installed kinds' and types' models in a generated JSON Schema or OpenAPI document
(docs/specs/kind-add-ons.md, "Validation"). A document never holds an empty ``oneOf`` or
``anyOf``: with nothing installed, a place no value may fill is ``{"not": {}}``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

NOTHING: dict[str, Any] = {"not": {}}


def put_models(
    defs: dict[str, Any],
    models: list[type[BaseModel]],
    ref_template: str,
    mode: Literal["validation", "serialization"],
) -> None:
    """Each model, and the models it nests, under its own name. A name already holding another
    schema fails: two kinds may not give different models one name."""
    for model in models:
        schema = model.model_json_schema(ref_template=ref_template, mode=mode)
        for name, sub in [*schema.pop("$defs", {}).items(), (model.__name__, schema)]:
            if defs.get(name, sub) != sub:
                raise ValueError(f"two different schemas are named {name!r}")
            defs[name] = sub


def panel_variants(obj: dict[str, Any], kinds: list[tuple[str, str]]) -> None:
    """A panel object holding ``kind`` and ``settings``: one variant per ``(kind, settings $ref)``,
    chosen by the sibling ``kind``."""
    if not kinds:
        obj["properties"]["kind"] = NOTHING
        return
    obj["oneOf"] = [
        {"properties": {"kind": {"const": k}, "settings": {"$ref": ref}}} for k, ref in kinds
    ]


def any_of(refs: list[str]) -> dict[str, Any]:
    return {"anyOf": [{"$ref": r} for r in refs]} if refs else NOTHING


def designation_place(properties: dict[str, Any], refs: list[str]) -> None:
    """``properties["designation"]``: one of the types' models, or null."""
    keep = {k: v for k, v in properties["designation"].items() if k in ("title", "description")}
    if "default" in properties["designation"]:
        keep["default"] = None
    place = {"anyOf": [{"oneOf": [{"$ref": r} for r in refs]}, {"type": "null"}]}
    properties["designation"] = {**(place if refs else {"type": "null"}), **keep}


OPENAPI_REF = "#/components/schemas/{model}"


def _ref(model: type[BaseModel]) -> str:
    return OPENAPI_REF.format(model=model.__name__)


def openapi_with_kinds(
    doc: dict[str, Any],
    kinds: list[Any],
    types: list[Any],
    bodies: list[type[BaseModel]],
) -> dict[str, Any]:
    """FastAPI's document with the request bodies routes validate by hand (``bodies``), and the
    installed kinds' and types' models in each panel and designation place."""
    comps = doc["components"]["schemas"]
    put_models(comps, bodies, OPENAPI_REF, "validation")
    put_models(comps, [k.SettingsIn for k in kinds], OPENAPI_REF, "validation")
    put_models(comps, [k.SettingsOut for k in kinds], OPENAPI_REF, "serialization")
    put_models(comps, [t.ModelIn for t in types], OPENAPI_REF, "validation")
    put_models(comps, [t.Model for t in types], OPENAPI_REF, "serialization")
    panel_variants(comps["PanelIn"], [(k.kind, _ref(k.SettingsIn)) for k in kinds])
    put = comps["PanelPutIn"]["properties"]
    put["settings"] = {
        **any_of([_ref(k.SettingsIn) for k in kinds]),
        "description": put["settings"]["description"],
    }
    out = comps["PanelOut"]
    out["oneOf"] = [
        {
            "properties": {
                "kind": {"const": k.kind},
                "installed": {"const": True},
                "settings": {"anyOf": [{"$ref": _ref(k.SettingsOut)}, {"type": "null"}]},
            }
        }
        for k in kinds
    ] + [{"properties": {"installed": {"const": False}, "settings": {"type": "null"}}}]
    designation_place(comps["DeviceSettingsIn"]["properties"], [_ref(t.ModelIn) for t in types])
    for name in ("DeviceOut", "DeviceSettingsOut"):
        designation_place(comps[name]["properties"], [_ref(t.Model) for t in types])
    for item in doc["paths"].values():
        for op in item.values():
            for media in op.get("requestBody", {}).get("content", {}).values():
                if "$ref" in media["schema"]:
                    media["schema"] = {"$ref": media["schema"]["$ref"]}
    return _without_none(doc)


def _without_none(v: Any) -> Any:
    """FastAPI encodes its document with ``exclude_none``, so no key holds null; the models put
    here after it follow the same rule."""
    if isinstance(v, dict):
        return {k: _without_none(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [_without_none(x) for x in v]
    return v
