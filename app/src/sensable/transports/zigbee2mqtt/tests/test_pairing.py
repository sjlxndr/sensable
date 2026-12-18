# SPDX-License-Identifier: Apache-2.0
"""Pairing and device removal from the UI (ADR-0015)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from typing import Any

import aiomqtt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.storage.tables import audit_log
from sensable.transports.zigbee2mqtt.catalog import ieee_of, zigbee_id
from tests.conftest import HeaderVerifier, site_config

from .conftest import bridge_devices, feed

T = "zigbee2mqtt"
H = {"X-Requested-With": "sensable"}
PERMIT = "/api/v1/transports/zigbee2mqtt/permit-join"
FEATURES = "/api/v1/features"
IMPORT = "/api/v1/features/import"
PLUG = "zigbee:0x282c020000000003"
SENSOR = "zigbee:0xa4c1380000000001"


class FakeZ2M:
    """Stands in for the MQTT client, answering bridge requests the way Zigbee2MQTT does.

    Modeled on Zigbee2MQTT's `lib/extension/bridge.ts` and zigbee-herdsman's `permitJoin`:
    `time` is required, more than 254 seconds is refused, `device` must resolve to a known
    device, a remove for an unknown id fails, and a device that does not answer the leave
    request fails unless the remove is forced. Every response echoes the request's
    `transaction` on `bridge/response/<request>`.
    """

    def __init__(self, ingest: Any, names: dict[str, str]) -> None:
        self.transports = ingest
        self.names = names  # ieee -> friendly name, as Zigbee2MQTT knows them
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.unresponsive: set[str] = set()
        self.silent = False
        self.broken = False
        self.refuse: set[str] = set()  # requests answered with an error whatever their body
        # Delivered ahead of the answer: on the response topic, or on the topic a pair names.
        self.before: list[Any] = []

    def _resolve(self, key: str) -> str | None:
        if key in self.names:
            return key
        return next((i for i, n in self.names.items() if n == key), None)

    def _answer(self, req: str, body: dict[str, Any]) -> dict[str, Any]:
        if req == "permit_join":
            if "time" not in body:
                return {"data": {}, "status": "error", "error": "Invalid payload"}
            time = int(body["time"])
            if time > 254:
                return {
                    "data": {},
                    "status": "error",
                    "error": "Cannot permit join for more than 254 seconds.",
                }
            data: dict[str, Any] = {"time": time}
            if body.get("device"):
                ieee = self._resolve(body["device"])
                if ieee is None:
                    return {
                        "data": {},
                        "status": "error",
                        "error": f"Device '{body['device']}' does not exist",
                    }
                data["device"] = self.names[ieee]
            return {"data": data, "status": "ok"}
        if req == "device/remove":
            data = {"id": body["id"], "block": False, "force": bool(body.get("force"))}
            ieee = self._resolve(body["id"])
            if ieee is None:
                return {
                    "data": data,
                    "status": "error",
                    "error": f"Device '{body['id']}' does not exist",
                }
            if ieee in self.unresponsive and not body.get("force"):
                return {
                    "data": data,
                    "status": "error",
                    "error": f"Failed to remove {body['id']} (Error: AREQ - ZDO - mgmtLeaveRsp after 10000ms)",
                }
            return {"data": data, "status": "ok"}
        return {"data": {}, "status": "error", "error": f"Unknown request '{req}'"}

    async def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        if self.broken:
            raise aiomqtt.MqttError("Operation timed out")
        body = json.loads(payload)
        self.sent.append((topic, body))
        prefix = f"{T}/bridge/request/"
        if self.silent or not topic.startswith(prefix):
            return
        req = topic[len(prefix) :]
        if req in self.refuse:
            resp = {"data": {}, "status": "error", "error": "Failed to permit join"}
        else:
            resp = self._answer(req, body)
        if "transaction" in body:
            resp["transaction"] = body["transaction"]
        here = f"{T}/bridge/response/{req}"
        msgs = [m if isinstance(m, tuple) else (here, m) for m in self.before]
        msgs.append((here, resp))
        raws = [(t, m if isinstance(m, bytes) else json.dumps(m).encode()) for t, m in msgs]

        async def deliver() -> None:
            for topic, raw in raws:
                await self.transports.handle(topic, raw)

        asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(deliver()))


@pytest.fixture
def paired(settings: Settings) -> Iterator[tuple[TestClient, FakeZ2M]]:
    app = create_app(
        settings,
        site_config(features={"pairing": True}),
        verifier=HeaderVerifier(),
        background=False,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", **H})
        feed(c, f"{T}/bridge/devices", bridge_devices())
        ingest = c.app.state.svc.transports  # type: ignore[attr-defined]
        fake = FakeZ2M(ingest, {d["ieee_address"]: d["friendly_name"] for d in bridge_devices()})
        ingest.connection("zigbee2mqtt").client = fake
        yield c, fake


def audits(c: TestClient) -> list[dict[str, Any]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]

    async def rows() -> list[dict[str, Any]]:
        async with svc.storage.engine.connect() as conn:
            res = await conn.execute(select(audit_log).order_by(audit_log.c.id))
            return [dict(r._mapping) for r in res]

    return c.portal.call(rows)


# ---------------------------------------------------------------- refusals


def test_disabled_by_default(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    assert client.get("/api/v1/site").json()["features"]["pairing"] is False
    r = client.post(PERMIT, json={"time": 60}, headers=H)
    assert r.status_code == 403 and "features.pairing" in r.json()["detail"]
    assert client.delete(PERMIT, headers=H).status_code == 403
    assert client.delete(f"/api/v1/devices/{PLUG}", headers=H).status_code == 403


@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_admin_only(paired: tuple[TestClient, FakeZ2M], user: str) -> None:
    c, fake = paired
    who = {"X-Test-User": user}
    assert c.post(PERMIT, json={"time": 60}, headers=who).status_code == 403
    assert c.delete(PERMIT, headers=who).status_code == 403
    assert c.delete(f"/api/v1/devices/{PLUG}", headers=who).status_code == 403
    assert fake.sent == []


def test_csrf_header_required(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    del c.headers["X-Requested-With"]
    assert c.post(PERMIT, json={"time": 60}).status_code == 403
    assert c.delete(PERMIT).status_code == 403
    assert c.delete(f"/api/v1/devices/{PLUG}").status_code == 403
    assert fake.sent == []


@pytest.mark.parametrize("time", [0, -1, 255, 1000])
def test_permit_join_time_range(paired: tuple[TestClient, FakeZ2M], time: int) -> None:
    c, fake = paired
    assert c.post(PERMIT, json={"time": time}).status_code == 422
    assert fake.sent == []


@pytest.mark.parametrize("device", ["nope", SENSOR, "greenhouse_th", "Coordinator"])
def test_permit_join_device_must_be_a_router(
    paired: tuple[TestClient, FakeZ2M], device: str
) -> None:
    c, fake = paired
    r = c.post(PERMIT, json={"time": 60, "device": device})
    assert r.status_code == 422 and "router" in r.json()["detail"]
    assert fake.sent == []


def test_permit_join_device_must_still_be_in_the_catalog(
    paired: tuple[TestClient, FakeZ2M],
) -> None:
    c, fake = paired
    feed(
        c,
        f"{T}/bridge/devices",
        [d for d in bridge_devices() if zigbee_id(d["ieee_address"]) != PLUG],
    )
    r = c.post(PERMIT, json={"time": 60, "device": "greenhouse_plug"})
    assert r.status_code == 422 and "router" in r.json()["detail"]
    assert fake.sent == []


@pytest.mark.parametrize("device_id", ["nope", "unknown-x"])
def test_remove_unknown_device(paired: tuple[TestClient, FakeZ2M], device_id: str) -> None:
    c, fake = paired
    feed(c, f"{T}/x", {"temperature": 1})  # placeholder device, not in the catalog
    placeholder = next(
        d["id"] for d in c.get("/api/v1/devices").json()["items"] if not d["in_catalog"]
    )
    target = placeholder if device_id == "unknown-x" else device_id
    assert c.delete(f"/api/v1/devices/{target}").status_code == 404
    assert fake.sent == []


# ---------------------------------------------------------------- behavior


def test_permit_join_open_and_close(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    r = c.post(PERMIT, json={"time": 120})
    assert r.status_code == 200 and r.json() == {"time": 120, "device": None}
    r = c.post(PERMIT, json={"time": 254, "device": "greenhouse_plug"})
    assert r.status_code == 200 and r.json() == {"time": 254, "device": PLUG}
    assert c.delete(PERMIT).status_code == 204
    topics = {t for t, _ in fake.sent}
    assert topics == {f"{T}/bridge/request/permit_join"}
    bodies = [{k: v for k, v in b.items() if k != "transaction"} for _, b in fake.sent]
    assert bodies == [{"time": 120}, {"time": 254, "device": "greenhouse_plug"}, {"time": 0}]
    assert all(isinstance(b["transaction"], str) for _, b in fake.sent)
    assert len({b["transaction"] for _, b in fake.sent}) == 3
    rows = audits(c)
    assert [(r["actor"], r["action"], r["target"]) for r in rows] == [
        ("admin@example.com", "bridge.permit_join", None),
        ("admin@example.com", "bridge.permit_join", PLUG),
        ("admin@example.com", "bridge.permit_join", None),
    ]
    assert [r["detail"]["time"] for r in rows] == [120, 254, 0]
    assert {r["detail"]["result"] for r in rows} == {"ok"}


def test_remove_device(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    assert c.delete(f"/api/v1/devices/{PLUG}").status_code == 204
    assert fake.sent[-1][0] == f"{T}/bridge/request/device/remove"
    # Zigbee2MQTT is asked by the bare IEEE address (docs/specs/transports.md, Phase 1).
    assert {k: v for k, v in fake.sent[-1][1].items() if k != "transaction"} == {
        "id": ieee_of(PLUG),
        "force": False,
    }
    # The friendly name resolves to the same device.
    assert c.delete("/api/v1/devices/outdoor_th").status_code == 204
    assert fake.sent[-1][1]["id"] == "0xa4c1380000000002"
    rows = audits(c)
    assert [(r["action"], r["target"], r["detail"]) for r in rows] == [
        ("device.remove", PLUG, {"force": False, "result": "ok"}),
        ("device.remove", "zigbee:0xa4c1380000000002", {"force": False, "result": "ok"}),
    ]


def test_failed_remove_then_force(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    fake.unresponsive.add(ieee_of(SENSOR))
    r = c.delete(f"/api/v1/devices/{SENSOR}")
    assert r.status_code == 502
    assert "mgmtLeaveRsp" in r.json()["detail"]
    r = c.delete(f"/api/v1/devices/{SENSOR}", params={"force": "true"})
    assert r.status_code == 204
    assert fake.sent[-1][1]["force"] is True
    assert [r["detail"]["result"] for r in audits(c)] == ["error", "ok"]


def test_zigbee2mqtt_error_is_reported(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    fake.names.pop(ieee_of(PLUG))  # Sensable still lists it; Zigbee2MQTT no longer knows it
    r = c.post(PERMIT, json={"time": 60, "device": "greenhouse_plug"})
    assert r.status_code == 502 and "does not exist" in r.json()["detail"]


def test_no_response_times_out(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    fake.silent = True
    c.app.state.svc.transports.running("zigbee2mqtt").request_timeout = 0.05  # type: ignore[attr-defined]
    assert c.post(PERMIT, json={"time": 60}).status_code == 504
    assert c.delete(f"/api/v1/devices/{PLUG}").status_code == 504
    assert [r["detail"]["result"] for r in audits(c)] == ["timeout", "timeout"]
    assert c.app.state.svc.transports.running("zigbee2mqtt")._pending == {}  # type: ignore[attr-defined]


def test_mqtt_disconnected(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, _ = paired
    c.app.state.svc.transports.connection("zigbee2mqtt").client = None  # type: ignore[attr-defined]
    assert c.post(PERMIT, json={"time": 60}).status_code == 503
    assert c.delete(f"/api/v1/devices/{PLUG}").status_code == 503
    assert audits(c) == []


def test_publish_failure(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    fake.broken = True
    r = c.post(PERMIT, json={"time": 60})
    assert r.status_code == 503 and "MQTT" in r.json()["detail"]
    assert audits(c) == []
    assert c.app.state.svc.transports.running("zigbee2mqtt")._pending == {}  # type: ignore[attr-defined]


def test_only_the_matching_response_answers(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    # While the request waits: another client's error, one with no transaction, a non-JSON body.
    err = {"data": {}, "status": "error", "error": "not yours"}
    fake.before = [{**err, "transaction": "someone-else"}, err, {**err, "transaction": 7}, b"x"]
    r = c.post(PERMIT, json={"time": 30})
    assert r.status_code == 200
    assert [r["detail"]["result"] for r in audits(c)] == ["ok"]
    assert c.app.state.svc.transports.running("zigbee2mqtt")._pending == {}  # type: ignore[attr-defined]


# ---------------------------------------------------------------- live state


def collect(c: TestClient, messages: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    """Feed messages and return what the live bus published meanwhile."""
    svc = c.app.state.svc  # type: ignore[attr-defined]

    async def go() -> list[dict[str, Any]]:
        out = []
        async with svc.bus.subscribe() as q:
            for topic, payload in messages:
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                await svc.transports.handle(topic, raw)
            while not q.empty():
                out.append(q.get_nowait())
        return out

    return c.portal.call(go)


def z2m_entry(c: TestClient) -> dict[str, Any]:
    (t,) = [t for t in c.get("/api/v1/site").json()["transports"] if t["kind"] == "zigbee2mqtt"]
    return t  # type: ignore[no-any-return]


def test_permit_join_state_from_bridge_info(client: TestClient) -> None:
    info = {"version": "2.14.3", "network": {"channel": 25}, "coordinator": {"type": "EmberZNet"}}
    end_ms = 1_764_331_200_000  # 2025-11-28T12:00:00Z
    msgs = collect(
        client,
        [(f"{T}/bridge/info", {**info, "permit_join": True, "permit_join_end": end_ms})],
    )
    b = z2m_entry(client)["details"]
    assert b["permit_join"] is True
    assert b["permit_join_end"].startswith("2025-11-28T12:00:00")
    (m,) = [m for m in msgs if m["event"] == "transport"]
    assert m["data"]["details"]["permit_join"] is True
    assert m["data"]["details"]["permit_join_end"].startswith("2025-11-28T12:00:00")
    # Closed: Zigbee2MQTT leaves the end time out.
    collect(client, [(f"{T}/bridge/info", {**info, "permit_join": False})])
    b = z2m_entry(client)["details"]
    assert b["permit_join"] is False and b["permit_join_end"] is None


def test_bridge_state_event_keeps_info(client: TestClient) -> None:
    feed(client, f"{T}/bridge/info", {"version": "2.14.3", "permit_join": False})
    (m,) = collect(client, [(f"{T}/bridge/state", {"state": "online"})])
    assert m["event"] == "transport"
    assert m["data"]["upstream"] == "online"
    assert {"label": "Version", "value": "2.14.3"} in m["data"]["facts"]


def test_join_events_are_relayed(client: TestClient) -> None:
    ieee = "0x90fd9ffffe6494fc"
    msgs = collect(
        client,
        [
            (
                f"{T}/bridge/event",
                {"type": "device_joined", "data": {"friendly_name": ieee, "ieee_address": ieee}},
            ),
            (
                f"{T}/bridge/event",
                {"type": "device_announce", "data": {"friendly_name": ieee, "ieee_address": ieee}},
            ),
            (
                f"{T}/bridge/event",
                {
                    "type": "device_interview",
                    "data": {
                        "friendly_name": ieee,
                        "status": "successful",
                        "ieee_address": ieee,
                        "supported": True,
                        "definition": {
                            "model": "LED1624G9",
                            "vendor": "IKEA",
                            "description": "<b>bulb</b>",
                        },
                    },
                },
            ),
            (
                f"{T}/bridge/event",
                {"type": "device_leave", "data": {"ieee_address": ieee, "friendly_name": 5}},
            ),
            (f"{T}/bridge/event", {"type": "device_interview", "data": "nonsense"}),
            (f"{T}/bridge/event", b"not json"),
        ],
    )
    pairing = [m["data"] for m in msgs if m["event"] == "pairing"]
    zid = f"zigbee:{ieee}"
    assert pairing == [
        {"type": "device_joined", "device": zid, "friendly_name": ieee},
        {
            "type": "device_interview",
            "device": zid,
            "friendly_name": ieee,
            "status": "successful",
            "supported": True,
            "model": "LED1624G9",
            "vendor": "IKEA",
            "description": "<b>bulb</b>",
        },
        {"type": "device_leave", "device": zid},
    ]


# ---------------------------------------------------------------- pairing turned off (#156)


def managed(c: TestClient) -> None:
    """Features switched into Sensable, so PATCH can change them; pairing starts on."""
    assert c.post(IMPORT).status_code == 200


def bodies(fake: FakeZ2M) -> list[tuple[str, dict[str, Any]]]:
    return [(t, {k: v for k, v in b.items() if k != "transaction"}) for t, b in fake.sent]


def closes(c: TestClient) -> list[tuple[str, str | None, dict[str, Any]]]:
    return [
        (r["actor"], r["target"], r["detail"])
        for r in audits(c)
        if r["action"] == "bridge.permit_join"
    ]


def pairing_on(c: TestClient) -> bool:
    on: bool = c.get("/api/v1/site").json()["features"]["pairing"]
    return on


def closed(result: str) -> list[tuple[str, str | None, dict[str, Any]]]:
    return [("sensable", None, {"time": 0, "reason": "pairing turned off", "result": result})]


@pytest.mark.parametrize("state", ["online", None])
def test_pairing_off_closes_the_window(
    paired: tuple[TestClient, FakeZ2M], state: str | None
) -> None:
    c, fake = paired
    if state is not None:
        feed(c, f"{T}/bridge/state", {"state": state})
    managed(c)
    assert c.patch(FEATURES, json={"pairing": False}).status_code == 200
    assert bodies(fake) == [(f"{T}/bridge/request/permit_join", {"time": 0})]
    assert closes(c) == closed("ok")
    assert not pairing_on(c)


def test_pairing_off_with_the_bridge_offline_sends_nothing(
    paired: tuple[TestClient, FakeZ2M],
) -> None:
    c, fake = paired
    feed(c, f"{T}/bridge/state", {"state": "offline"})
    managed(c)
    assert c.patch(FEATURES, json={"pairing": False}).status_code == 200
    assert fake.sent == []
    assert closes(c) == []
    assert not pairing_on(c)


@pytest.mark.parametrize(
    ("first", "step"),
    [
        ({"pairing": False}, {"pairing": True}),
        (None, {"control": True}),
        ({"pairing": False}, {"control": True}),
    ],
    ids=["pairing-on", "control-while-on", "control-while-off"],
)
def test_other_changes_send_nothing(
    paired: tuple[TestClient, FakeZ2M], first: dict[str, bool] | None, step: dict[str, bool]
) -> None:
    c, fake = paired
    managed(c)
    if first is not None:
        assert c.patch(FEATURES, json=first).status_code == 200
    fake.sent.clear()
    before = len(closes(c))
    assert c.patch(FEATURES, json=step).status_code == 200
    assert fake.sent == []
    assert len(closes(c)) == before


@pytest.mark.parametrize("failure", ["error", "timeout", "disconnected", "broken"])
def test_a_failed_close_does_not_fail_the_switch(
    paired: tuple[TestClient, FakeZ2M], failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    c, fake = paired
    managed(c)
    ingest = c.app.state.svc.transports  # type: ignore[attr-defined]
    if failure == "error":
        fake.refuse = {"permit_join"}
    elif failure == "timeout":
        fake.silent = True
        ingest.running("zigbee2mqtt").request_timeout = 0.05
    elif failure == "disconnected":
        ingest.connection("zigbee2mqtt").client = None
    else:
        fake.broken = True
    assert c.patch(FEATURES, json={"pairing": False}).status_code == 200
    assert not pairing_on(c)
    result = {"error": "error", "timeout": "timeout"}.get(failure, "unreachable")
    assert closes(c) == closed(result)
    assert ingest.running("zigbee2mqtt")._pending == {}
    warned = [r for r in caplog.records if r.name == "sensable.transports.zigbee2mqtt.bridge"]
    assert [(r.levelname, r.result) for r in warned] == [("WARNING", result)]


def test_pairing_back_on_before_the_close_sends_nothing(
    paired: tuple[TestClient, FakeZ2M],
) -> None:
    c, fake = paired
    managed(c)
    assert c.patch(FEATURES, json={"pairing": False}).status_code == 200
    assert c.patch(FEATURES, json={"pairing": True}).status_code == 200
    fake.sent.clear()
    before = len(closes(c))
    svc = c.app.state.svc  # type: ignore[attr-defined]
    closer = svc.transports.running("zigbee2mqtt")
    c.portal.call(closer.on_features, svc.features.values, {"pairing": False})
    assert fake.sent == []
    assert len(closes(c)) == before


# ---------------------------------------------------------------- PairingOpened (pairing-push.md)


def openings(c: TestClient) -> list[tuple[str, str | None]]:
    """Every ``PairingOpened`` the core is handed from now on, as (title, opener)."""
    got: list[tuple[str, str | None]] = []

    async def hook(title: str, ev: Any) -> None:
        got.append((title, ev.opener))

    c.app.state.svc.ingest.pairing = hook  # type: ignore[attr-defined]
    return got


def info(c: TestClient, permit: Any) -> None:
    feed(c, f"{T}/bridge/info", {"version": "2.14.3", "permit_join": permit})


def test_an_opening_emits_one_pairing_opened(client: TestClient) -> None:
    got = openings(client)
    info(client, False)
    info(client, True)
    assert got == [("Zigbee2MQTT", None)]
    info(client, True)  # extended, or replayed after a reconnect
    assert len(got) == 1
    info(client, False)
    info(client, True)
    assert len(got) == 2


def test_the_first_bridge_info_open_is_an_opening(client: TestClient) -> None:
    got = openings(client)
    info(client, True)
    assert got == [("Zigbee2MQTT", None)]


@pytest.mark.parametrize("before", [None, "yes", 1])
def test_a_permit_join_that_was_not_a_boolean_then_true_is_an_opening(
    client: TestClient, before: Any
) -> None:
    got = openings(client)
    if before is None:
        feed(client, f"{T}/bridge/info", {"version": "2.14.3"})
    else:
        info(client, before)
    info(client, True)
    assert got == [("Zigbee2MQTT", None)]


def test_an_opening_from_sensable_names_its_admin(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, _ = paired
    got = openings(c)
    info(c, False)
    assert c.post(PERMIT, json={"time": 60}).status_code == 200
    info(c, True)
    assert got == [("Zigbee2MQTT", "admin@example.com")]
    info(c, False)
    info(c, True)  # the record was used up
    assert got[1] == ("Zigbee2MQTT", None)


def test_an_opening_seen_before_the_answer_still_names_its_admin(
    paired: tuple[TestClient, FakeZ2M],
) -> None:
    c, fake = paired
    got = openings(c)
    info(c, False)
    fake.before = [(f"{T}/bridge/info", {"version": "2.14.3", "permit_join": True})]
    assert c.post(PERMIT, json={"time": 60}).status_code == 200
    assert got == [("Zigbee2MQTT", "admin@example.com")]


def test_a_failed_request_names_nobody(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, fake = paired
    got = openings(c)
    info(c, False)
    fake.refuse = {"permit_join"}
    assert c.post(PERMIT, json={"time": 60}).status_code == 502
    info(c, True)
    assert got == [("Zigbee2MQTT", None)]


def test_a_close_request_clears_the_record(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, _ = paired
    got = openings(c)
    info(c, False)
    assert c.post(PERMIT, json={"time": 60}).status_code == 200
    assert c.delete(PERMIT).status_code == 204
    info(c, True)
    assert got == [("Zigbee2MQTT", None)]


def test_an_expired_record_names_nobody(
    paired: tuple[TestClient, FakeZ2M], monkeypatch: pytest.MonkeyPatch
) -> None:
    c, _ = paired
    got = openings(c)
    info(c, False)
    clock = [1000.0]
    monkeypatch.setattr("sensable.transports.zigbee2mqtt.bridge.time.monotonic", lambda: clock[0])
    assert c.post(PERMIT, json={"time": 60}).status_code == 200
    bridge = c.app.state.svc.transports.connection(T).running  # type: ignore[attr-defined]
    clock[0] += bridge.request_timeout + 5.1
    info(c, True)
    assert got == [("Zigbee2MQTT", None)]


@pytest.mark.parametrize(("failure", "status"), [("timeout", 504), ("broken", 503)])
def test_an_unanswered_request_names_nobody(
    paired: tuple[TestClient, FakeZ2M], failure: str, status: int
) -> None:
    c, fake = paired
    got = openings(c)
    info(c, False)
    if failure == "timeout":
        fake.silent = True
        c.app.state.svc.transports.running(T).request_timeout = 0.05  # type: ignore[attr-defined]
    else:
        fake.broken = True
    assert c.post(PERMIT, json={"time": 60}).status_code == status
    info(c, True)
    assert got == [("Zigbee2MQTT", None)]


def test_turning_pairing_off_clears_the_record(paired: tuple[TestClient, FakeZ2M]) -> None:
    c, _ = paired
    got = openings(c)
    feed(c, f"{T}/bridge/state", {"state": "online"})
    managed(c)
    info(c, False)
    assert c.post(PERMIT, json={"time": 60}).status_code == 200
    assert c.patch(FEATURES, json={"pairing": False}).status_code == 200
    info(c, True)
    assert got == [("Zigbee2MQTT", None)]
