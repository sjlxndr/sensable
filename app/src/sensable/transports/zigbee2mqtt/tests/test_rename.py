# SPDX-License-Identifier: Apache-2.0
"""Renaming a device through Zigbee2MQTT's bridge API (docs/adr/0016-rename-devices-from-the-zbui-ui.md)."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import aiomqtt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.storage.tables import audit_log
from sensable.transports.zigbee2mqtt.catalog import ieee_of, zigbee_id
from tests.conftest import REPO, HeaderVerifier, site_config
from tests.kinds import PROBE

from .conftest import bridge_devices, feed

H = {"X-Requested-With": "sensable"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
OPERATOR = {**H, "X-Test-User": "op@example.com"}
TH = "zigbee:0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "zigbee:0xa4c1380000000002"  # outdoor_th
PLUG = "zigbee:0x282c020000000003"  # greenhouse_plug
FRESH = "0x4ce175535aad0000"  # joined, never renamed: its friendly name is its IEEE address
REQUEST = "zigbee2mqtt/bridge/request/device/rename"
RESPONSE = "zigbee2mqtt/bridge/response/device/rename"

_CONTROL = {
    *range(0x00, 0x20),
    *range(0x7F, 0xA0),
    *range(0xFDD0, 0xFDF0),
}


def z2m_name_errors(name: str) -> str | None:
    """Zigbee2MQTT 2.14.3's validateFriendlyName (lib/util/utils.ts), first error only."""
    if not name:
        return "friendly_name must be at least 1 char long"
    if name.startswith("/") or name.endswith("/"):
        return "friendly_name is not allowed to end or start with /"
    if any(ord(c) in _CONTROL or ord(c) in (0xFFFE, 0xFFFF) for c in name):
        return "friendly_name is not allowed to contain control char"
    if re.search(r"/[0-9]*$", name):
        return f"Friendly name cannot end with a \"/DIGIT\" ('{name}')"
    if "#" in name or "+" in name:
        return f"MQTT wildcard (+ and #) not allowed in friendly_name ('{name}')"
    return None


# ECMAScript WhiteSpace and LineTerminator: what JS String.prototype.trim() strips.
_JS_SPACE = set("\t\n\v\f\r \xa0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff") | {
    chr(c) for c in range(0x2000, 0x200B)
}


def js_trim(s: str) -> str:
    i, j = 0, len(s)
    while i < j and s[i] in _JS_SPACE:
        i += 1
    while j > i and s[j - 1] in _JS_SPACE:
        j -= 1
    return s[i:j]


class FakeZ2M:
    """Stands in for the MQTT client, with Zigbee2MQTT 2.14.3 answering rename requests.

    It refuses what the real bridge refuses (`renameEntity`, `changeFriendlyName`): a bad
    payload, an invalid name, a name or id another device or group already has, an unknown
    device. On success it answers in the real order: clear the old state topic, republish
    `bridge/devices`, republish the device's cached state under the new name, then the response.
    Its cache holds what `report` fed, merged, without the keys Zigbee2MQTT does not cache. It
    republishes nothing for a device the test has not reported for, where Zigbee2MQTT would
    still send the device's `last_seen` and `linkquality` if it had heard from it.
    """

    def __init__(self, devices: list[dict[str, Any]]) -> None:
        self.devices = [dict(d) for d in devices]
        self.groups: list[dict[str, Any]] = []
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.mode = "z2m"  # z2m | silent | wrong_txn | wrong_topic | raise
        self.transports: Any = None
        self.cache: dict[str, dict[str, Any]] = {}

    async def report(self, ieee: str, payload: dict[str, Any], at: datetime) -> None:
        """A message from the device, as Zigbee2MQTT publishes and caches it."""
        name = next(d["friendly_name"] for d in self.devices if d["ieee_address"] == ieee)
        cached = {k: v for k, v in payload.items() if k not in _UNCACHED}
        self.cache[ieee] = {**self.cache.get(ieee, {}), **cached}
        await self.transports.handle(f"zigbee2mqtt/{name}", _raw(payload), at)

    async def publish(self, topic: str, payload: str, qos: int = 0, **_: Any) -> None:
        if self.mode == "raise":
            raise aiomqtt.MqttError("connection lost")
        body = json.loads(payload)
        self.sent.append((topic, body))
        if topic == REQUEST:
            asyncio.get_running_loop().create_task(self._answer(body))

    def _find(self, key: str) -> dict[str, Any] | None:
        return next(
            (d for d in self.devices if key in (d["friendly_name"], d["ieee_address"])), None
        )

    def _rename(self, msg: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(msg.get("from"), str) or not isinstance(msg.get("to"), str):
            raise ValueError("Invalid payload")
        dev = self._find(msg["from"])
        if dev is None:
            raise ValueError(f"Device or group '{msg['from']}' does not exist")
        to = js_trim(msg["to"])
        err = z2m_name_errors(to)
        if err:
            raise ValueError(err)
        in_use = self._find(to) or any(
            to in (g["friendly_name"], str(g["id"])) for g in self.groups
        )
        if in_use:
            raise ValueError(f"friendly_name '{to}' is already in use")
        old = dev["friendly_name"]
        dev["friendly_name"] = to
        return {"from": old, "to": to, "homeassistant_rename": False, "ieee": dev["ieee_address"]}

    async def _answer(self, msg: dict[str, Any]) -> None:
        handle = self.transports.handle
        txn = msg.get("transaction")
        if self.mode == "silent":
            return
        if self.mode == "wrong_txn":
            await handle(RESPONSE, _raw({"data": {}, "status": "ok", "transaction": "other"}))
            await handle(RESPONSE, _raw({"data": {}, "status": "ok"}))
            return
        if self.mode == "wrong_topic":
            topic = "zigbee2mqtt/bridge/response/device/remove"
            await handle(topic, _raw({"data": {}, "status": "ok", "transaction": txn}))
            return
        try:
            data = self._rename(msg)
        except ValueError as exc:
            reply = {"data": {}, "status": "error", "error": str(exc), "transaction": txn}
            await handle(RESPONSE, _raw(reply))
            return
        await handle(f"zigbee2mqtt/{data['from']}", b"")
        await handle("zigbee2mqtt/bridge/devices", _raw(self.devices))
        cached = self.cache.get(data.pop("ieee"))
        if cached:
            await handle(f"zigbee2mqtt/{data['to']}", _raw(cached))
        await handle(RESPONSE, _raw({"data": data, "status": "ok", "transaction": txn}))


# A subset of CACHE_IGNORE_PROPERTIES in Zigbee2MQTT 2.14.3's dist/state.js.
_UNCACHED = {"action", "button", "elapsed"}


def _raw(v: Any) -> bytes:
    return json.dumps(v).encode()


def catalog() -> list[dict[str, Any]]:
    fresh = {"ieee_address": FRESH, "friendly_name": FRESH, "type": "EndDevice"}
    return [*bridge_devices(), fresh]


@contextmanager
def stack(
    settings: Settings, cfg: SiteConfig | None = None
) -> Iterator[tuple[TestClient, FakeZ2M]]:
    app = create_app(
        settings,
        cfg or site_config(),
        kinds=[PROBE],
        verifier=HeaderVerifier(),
        background=False,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", catalog())
        z2m = FakeZ2M(catalog())
        ingest = c.app.state.svc.transports  # type: ignore[attr-defined]
        z2m.transports = ingest
        ingest.connection("zigbee2mqtt").client = z2m
        ingest.running("zigbee2mqtt").rename_timeout = 0.3
        yield c, z2m


def rename(c: TestClient, device: str, name: str, headers: dict[str, str] | None = None) -> Any:
    return c.put(f"/api/v1/devices/{device}/name", json={"name": name}, headers=headers or H)


def rename_audits(c: TestClient) -> list[dict[str, Any]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]

    async def go() -> list[dict[str, Any]]:
        async with svc.storage.engine.connect() as conn:
            q = select(audit_log).where(audit_log.c.action == "device.rename")
            return [dict(r) for r in (await conn.execute(q)).mappings().all()]

    return c.portal.call(go)  # type: ignore[union-attr]


# ---------------------------------------------------------------- success
def test_rename_publishes_and_answers_once_zigbee2mqtt_confirms(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        r = rename(c, TH, "  Bench sensor\ufeff")
        assert r.status_code == 200, r.text
        assert r.json() == {"from": "greenhouse_th", "to": "Bench sensor"}
        [(topic, body)] = z2m.sent
        assert topic == REQUEST
        # Zigbee2MQTT is asked by the bare IEEE address (docs/specs/transports.md, Phase 1).
        assert body["from"] == ieee_of(TH) and body["to"] == "Bench sensor"
        assert isinstance(body["transaction"], str) and body["transaction"]
        # A 200 means the registry already has the new name.
        reg = c.app.state.svc.registry  # type: ignore[attr-defined]
        assert reg.get(TH).friendly_name == "Bench sensor"
        d = c.get(f"/api/v1/devices/{TH}").json()
        # The old name-keyed entry (label "Greenhouse sensor") no longer matches.
        assert d["friendly_name"] == "Bench sensor" and d["label"] == "Bench sensor"
        assert d["id"] == TH
        [a] = rename_audits(c)
        assert a["actor"] == "admin@example.com" and a["target"] == TH
        assert a["detail"] == {"from": "greenhouse_th", "to": "Bench sensor", "result": "ok"}


def test_transactions_are_unique(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        assert rename(c, TH, "one").status_code == 200
        assert rename(c, TH, "two").status_code == 200
        assert z2m.sent[0][1]["transaction"] != z2m.sent[1][1]["transaction"]


def test_name_match_is_case_sensitive(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        assert rename(c, TH, "Outdoor_TH").status_code == 200
        assert z2m.sent[0][1]["to"] == "Outdoor_TH"


def test_control_characters_at_the_ends_are_trimmed(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        assert rename(c, TH, "\x1cBench\x85").status_code == 200
        assert z2m.sent[0][1]["to"] == "Bench"


def test_rename_leaves_a_stale_alert_firing(settings: Settings) -> None:
    """docs/specs/republished-state.md: the republished state is not a report."""
    t0 = datetime(2026, 1, 1, 6, tzinfo=UTC)
    with stack(settings) as (c, z2m):
        svc = c.app.state.svc  # type: ignore[attr-defined]
        events: list[Any] = []

        async def capture(ev: Any) -> None:
            events.append(ev)

        svc.alerts.listeners = [capture]
        report = {"temperature": 20.5, "linkquality": 120, "action": "single"}
        report["last_seen"] = "2026-01-01T06:00:00.000Z"
        c.portal.call(z2m.report, ieee_of(TH), report, t0)  # type: ignore[union-attr]
        c.portal.call(svc.alerts.tick, t0 + timedelta(hours=3))  # type: ignore[union-attr]
        assert [(e.rule.id, e.kind) for e in events] == [("stale", "fired")]
        stored = c.portal.call(svc.storage.list_messages, TH, 10, None)  # type: ignore[union-attr]

        assert rename(c, TH, "Bench sensor").status_code == 200
        assert [(e.rule.id, e.kind) for e in events] == [("stale", "fired")]
        assert c.portal.call(svc.storage.list_messages, TH, 10, None) == stored  # type: ignore[union-attr]
        dev = svc.registry.get(TH)
        assert dev.last_seen == t0
        url = f"/api/v1/devices/{TH}/properties/temperature/readings"
        series = c.get(url, params={"from": "2026-01-01T00:00:00Z", "resolution": "raw"}).json()
        assert [p["value"] for p in series["items"]] == [20.5]  # the report, not the republish

        later = {**report, "last_seen": "2026-01-01T09:30:00.000Z"}
        del later["action"]
        c.portal.call(z2m.report, ieee_of(TH), later, t0 + timedelta(hours=3, minutes=30))  # type: ignore[union-attr]
        assert [(e.rule.id, e.kind) for e in events] == [("stale", "fired"), ("stale", "resolved")]


# ---------------------------------------------------------------- Zigbee2MQTT says no
def test_zigbee2mqtt_error_is_a_conflict_and_audited(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        z2m.groups = [{"id": 7, "friendly_name": "lights"}]
        r = rename(c, TH, "lights")
        assert r.status_code == 409
        assert "friendly_name 'lights' is already in use" in r.json()["detail"]
        assert rename(c, TH, "7").status_code == 409
        details = [a["detail"] for a in rename_audits(c)]
        assert details == [
            {"from": "greenhouse_th", "to": "lights", "result": "error"},
            {"from": "greenhouse_th", "to": "7", "result": "error"},
        ]


def test_no_response_times_out_and_is_audited(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        z2m.mode = "silent"
        r = rename(c, TH, "Bench")
        assert r.status_code == 504
        detail = r.json()["detail"]
        assert "./sensable build" in detail and "./sensable up" in detail
        [a] = rename_audits(c)
        assert a["detail"] == {"from": "greenhouse_th", "to": "Bench", "result": "timeout"}


@pytest.mark.parametrize("mode", ["wrong_txn", "wrong_topic"])
def test_response_must_match_topic_and_transaction(settings: Settings, mode: str) -> None:
    with stack(settings) as (c, z2m):
        z2m.mode = mode
        assert rename(c, TH, "Bench").status_code == 504


def test_not_connected_is_unavailable_and_not_audited(settings: Settings) -> None:
    with stack(settings) as (c, _):
        c.app.state.svc.transports.connection("zigbee2mqtt").client = None  # type: ignore[attr-defined]
        assert rename(c, TH, "Bench").status_code == 503
        assert rename_audits(c) == []


def test_publish_failure_is_unavailable_and_not_audited(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        z2m.mode = "raise"
        assert rename(c, TH, "Bench").status_code == 503
        assert rename_audits(c) == []


# ---------------------------------------------------------------- refused before publishing
INVALID = [
    "",
    "   ",
    "x" * 256,
    "/lead",
    "trail/",
    "bench/2",
    "bench/",
    "a+b",
    "a#b",
    "a\x00b",
    "a\x1fb",
    "a\x7fb",
    "a\x80b",
    "a\x9fb",
    "a\ufdd0b",
    "a\ufdefb",
    "a\ufffeb",
    "a\uffffb",
    "a/b/c/d",
    "bridge",
    "bridge/x",
    "bench/set",
    "bench/get",
    "bench/availability",
    "a/set/b",
    "greenhouse_th",
]


@pytest.mark.parametrize("name", INVALID)
def test_invalid_names_are_refused_before_publishing(settings: Settings, name: str) -> None:
    with stack(settings) as (c, z2m):
        r = rename(c, TH, name)
        assert r.status_code == 422, (name, r.text)
        assert z2m.sent == []
        assert rename_audits(c) == []


def test_longest_and_deepest_names_are_accepted(settings: Settings) -> None:
    with stack(settings) as (c, _):
        assert rename(c, TH, "x" * 255).status_code == 200
        assert rename(c, TH, "a/b/c").status_code == 200
        assert rename(c, TH, "bench/2a").status_code == 200


@pytest.mark.parametrize("name", ["outdoor_th", OUTDOOR, ieee_of(OUTDOOR), TH, ieee_of(TH)])
def test_names_other_catalog_devices_hold_conflict(settings: Settings, name: str) -> None:
    with stack(settings) as (c, z2m):
        r = rename(c, TH, name)
        assert r.status_code == 409
        assert z2m.sent == []


def test_hidden_catalog_devices_count_for_conflicts(settings: Settings) -> None:
    cfg = site_config(devices={"outdoor_th": {"hidden": True}})
    with stack(settings, cfg) as (c, z2m):
        assert rename(c, TH, "outdoor_th").status_code == 409
        assert z2m.sent == []


def test_removed_devices_and_placeholders_do_not_conflict(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        feed(c, "zigbee2mqtt/ghost", {"temperature": 1})
        feed(
            c,
            "zigbee2mqtt/bridge/devices",
            [d for d in catalog() if zigbee_id(d["ieee_address"]) != OUTDOOR],
        )
        z2m.devices = [d for d in z2m.devices if zigbee_id(d["ieee_address"]) != OUTDOOR]
        assert rename(c, TH, "outdoor_th").status_code == 200
        assert rename(c, PLUG, "ghost").status_code == 200


def test_device_not_in_catalog_conflicts(settings: Settings) -> None:
    with stack(settings) as (c, z2m):
        feed(c, "zigbee2mqtt/ghost", {"temperature": 1})
        ghost = c.app.state.svc.registry.get("ghost").id  # type: ignore[attr-defined]
        assert ghost.startswith("zigbee:unknown-")
        assert rename(c, ghost, "Ghost").status_code == 409
        feed(
            c,
            "zigbee2mqtt/bridge/devices",
            [d for d in catalog() if zigbee_id(d["ieee_address"]) != OUTDOOR],
        )
        assert rename(c, OUTDOOR, "Outdoor").status_code == 409
        assert z2m.sent == []


# ---------------------------------------------------------------- access
def test_roles_csrf_and_unknown_devices(settings: Settings) -> None:
    cfg = site_config(devices={"outdoor_th": {"hidden": True}})
    with stack(settings, cfg) as (c, z2m):
        url = f"/api/v1/devices/{TH}/name"
        for who in (VIEWER, OPERATOR):
            assert c.get(url, headers=who).status_code == 403
            assert rename(c, TH, "Bench", who).status_code == 403
        assert c.put(url, json={"name": "Bench"}).status_code == 403  # no CSRF header
        assert c.get("/api/v1/devices/nope/name").status_code == 404
        assert rename(c, "nope", "Bench").status_code == 404
        assert c.get(f"/api/v1/devices/{OUTDOOR}/name").status_code == 404
        assert rename(c, OUTDOOR, "Bench").status_code == 404
        assert z2m.sent == []


# ---------------------------------------------------------------- config references
def test_name_refs_list_references_by_friendly_name(settings: Settings) -> None:
    cfg = site_config(
        kinds=[PROBE],
        devices={
            "greenhouse_th": {"label": "Greenhouse sensor"},
            TH: {"label": "By address"},
            "outdoor_th": {"label": "Outdoor"},
        },
        panels=[
            {
                "kind": "probe",
                "id": "by-name",
                "location": "greenhouse",
                "title": "By name",
                "settings": {
                    "lines": [
                        {"device": "outdoor_th", "property": "temperature"},
                        {"device": "greenhouse_th", "property": "temperature"},
                    ],
                    "shade": ["greenhouse_th"],
                },
            },
            {
                "kind": "probe",
                "id": "by-ieee",
                "location": "greenhouse",
                "title": "By IEEE",
                "settings": {
                    "lines": [{"device": TH, "property": "temperature"}],
                    "shade": [TH],
                },
            },
        ],
        alerts={
            "rules": [
                {
                    "id": "th-cold",
                    "name": "TH cold",
                    "match": {"device": "greenhouse_th"},
                    "property": "temperature",
                    "below": 4,
                },
                {
                    "id": "th-hot",
                    "name": "TH hot",
                    "match": {"device": TH},
                    "property": "temperature",
                    "above": 40,
                },
            ]
        },
    )
    with stack(settings, cfg) as (c, _):
        r = c.get(f"/api/v1/devices/{TH}/name")
        assert r.status_code == 200
        assert r.json() == {
            "name": "greenhouse_th",
            "name_refs": [
                "devices.greenhouse_th",
                "alerts.rules.th-cold.match.device",
                "panels.by-name.settings.lines.1.device",
                "panels.by-name.settings.shade.0",
            ],
            "id_label": "By address",
        }
        out = c.get(f"/api/v1/devices/{OUTDOOR}/name").json()
        assert out == {
            "name": "outdoor_th",
            "name_refs": ["devices.outdoor_th", "panels.by-name.settings.lines.0.device"],
            "id_label": None,
        }
        assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
        r = c.get(f"/api/v1/devices/{TH}/name").json()
        assert r["name_refs"] == ["alerts.rules.th-cold.match.device"]
        assert r["id_label"] == "By address"  # the ID key wins over the friendly-name key
        assert c.get(f"/api/v1/devices/{OUTDOOR}/name").json()["id_label"] == "Outdoor"


def test_an_unrenamed_devices_address_is_a_name_a_rename_leaves_behind(
    settings: Settings,
) -> None:
    """A bare IEEE address is the friendly name of a device never renamed, so a rename leaves
    it naming nothing; its device ID does not (docs/specs/transports.md, Phase 1)."""
    cfg = site_config(
        devices={FRESH: {"label": "Kitchen"}},
        alerts={
            "rules": [
                {
                    "id": "k",
                    "name": "K",
                    "match": {"device": FRESH},
                    "property": "temperature",
                    "below": 4,
                }
            ]
        },
    )
    with stack(settings, cfg) as (c, _):
        r = c.get(f"/api/v1/devices/{zigbee_id(FRESH)}/name").json()
        assert r == {
            "name": FRESH,
            "name_refs": [f"devices.{FRESH}", "alerts.rules.k.match.device"],
            "id_label": None,
        }
    by_id = site_config(devices={zigbee_id(FRESH): {"label": "Kitchen"}})
    with stack(settings, by_id) as (c, _):
        r = c.get(f"/api/v1/devices/{zigbee_id(FRESH)}/name").json()
        assert r == {"name": FRESH, "name_refs": [], "id_label": "Kitchen"}


# ---------------------------------------------------------------- rendering
def test_web_renders_no_markup_from_strings() -> None:
    # Textual property: names and Zigbee2MQTT error text must never reach the DOM as markup.
    hits = [
        str(p.relative_to(REPO))
        for p in (REPO / "web" / "src").rglob("*")
        if p.suffix in {".svelte", ".ts", ".js"}
        and ("{@html" in p.read_text() or "innerHTML" in p.read_text())
    ]
    assert hits == []


def test_response_after_timeout_is_ignored(settings: Settings) -> None:
    # asyncio.timeout cancels the waiting future before bridge_request's finally drops it, so a
    # response handled in between finds a cancelled future.
    with stack(settings) as (c, _):
        ingest = c.app.state.svc.transports  # type: ignore[attr-defined]

        async def go() -> None:
            fut = asyncio.get_running_loop().create_future()
            fut.cancel()
            ingest.running("zigbee2mqtt")._pending[("device/rename", "late")] = fut
            await ingest.handle(RESPONSE, _raw({"data": {}, "status": "ok", "transaction": "late"}))
            del ingest.running("zigbee2mqtt")._pending[("device/rename", "late")]

        c.portal.call(go)  # type: ignore[union-attr]
