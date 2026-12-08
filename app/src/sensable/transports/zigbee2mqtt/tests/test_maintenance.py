# SPDX-License-Identifier: Apache-2.0
"""Re-interview and reconfigure, tracked in the background.

Specs: docs/specs/z2m-maintenance.md (the routes and their refusals) and
docs/specs/maintenance-tracking.md (the tracking, which amends it).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.transports.zigbee2mqtt.catalog import ieee_of, zigbee_id
from tests.conftest import HeaderVerifier, site_config

from .conftest import bridge_devices, feed
from .test_pairing import FakeZ2M, audits

T = "zigbee2mqtt"
H = {"X-Requested-With": "sensable"}
PLUG = "zigbee:0x282c020000000003"
SENSOR = "zigbee:0xa4c1380000000001"
OUTDOOR = "zigbee:0xa4c1380000000002"
ACTIONS = ["interview", "configure"]


class FakeMaintenanceZ2M(FakeZ2M):
    """Also answers `device/interview` and `device/configure` as Zigbee2MQTT 2.14.3 does.

    Modeled on `deviceInterview` in `lib/extension/bridge.ts` with `Device.reInterview` in
    `lib/model/device.ts`, and the request handler in `lib/extension/configure.ts`: a payload
    without `id` is invalid, an id resolving to no device does not exist, an interview the
    device does not answer fails with its name and IEEE address, a device whose definition has
    no `configure` step cannot be configured, and a configure the device does not answer fails.
    On success both answer `{"id": <the id sent>}`.
    """

    def __init__(self, ingest: Any, names: dict[str, str]) -> None:
        super().__init__(ingest, names)
        self.not_configurable: set[str] = set()
        self.foreign = False  # answer under another request's transaction
        self.hold: asyncio.Event | None = None  # the next publish waits for it
        self.during = False  # answer before the publish returns, as a broker may

    async def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        if self.hold is not None:
            hold, self.hold = self.hold, None
            await hold.wait()
        if self.foreign:
            body = json.loads(payload)
            payload = json.dumps({**body, "transaction": "someone-else"})
        if not self.during:
            await super().publish(topic, payload, qos)
            return
        body = json.loads(payload)
        self.sent.append((topic, body))
        req = topic[len(f"{T}/bridge/request/") :]
        resp = {**self._answer(req, body), "transaction": body["transaction"]}
        await self.transports.handle(f"{T}/bridge/response/{req}", json.dumps(resp).encode())

    def _answer(self, req: str, body: dict[str, Any]) -> dict[str, Any]:
        if req not in ("device/interview", "device/configure"):
            return super()._answer(req, body)

        def err(text: str) -> dict[str, Any]:
            return {"data": {}, "status": "error", "error": text}

        key = body.get("id")
        if key is None:
            return err("Invalid payload")
        ieee = self._resolve(key)
        if ieee is None:
            return err(f"Device '{key}' does not exist")
        name = self.names[ieee]
        if req == "device/interview":
            if ieee in self.unresponsive:
                return err(
                    f"Interview of '{name}' ({ieee}) failed: Error: Interview failed because "
                    "can not get node descriptor"
                )
            return {"data": {"id": key}, "status": "ok"}
        if ieee in self.not_configurable:
            return err(f"Device '{name}' cannot be configured")
        if ieee in self.unresponsive:
            return err("Failed to configure (ZCL command timeout)")
        return {"data": {"id": key}, "status": "ok"}


def url(device_id: str, action: str) -> str:
    return f"/api/v1/transports/zigbee2mqtt/devices/{device_id}/{action}"


def wait(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


class Stack:
    def __init__(self, c: TestClient, fake: FakeMaintenanceZ2M) -> None:
        self.c = c
        self.fake = fake
        self.svc: Any = c.app.state.svc  # type: ignore[attr-defined]
        self.tracker = self.svc.transports.running("zigbee2mqtt").maintenance
        self.events: list[dict[str, Any]] = []
        publish = self.svc.bus.publish

        def spy(event: str, data: dict[str, Any]) -> None:
            if event == "maintenance":
                self.events.append(json.loads(json.dumps(data, default=str)))
            publish(event, data)

        self.svc.bus.publish = spy

    def requests(self, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
        r = self.c.get("/api/v1/transports/zigbee2mqtt/maintenance", headers=headers or {})
        assert r.status_code == 200, r.text
        return r.json()

    def one(self, request_id: str) -> dict[str, Any]:
        return next(r for r in self.requests() if r["id"] == request_id)

    def ended(self, request_id: str) -> dict[str, Any]:
        wait(lambda: self.one(request_id)["status"] != "pending")
        return self.one(request_id)

    def requested(self) -> list[tuple[str, dict[str, Any]]]:
        return [(t, b) for t, b in self.fake.sent if "/bridge/request/device/" in t]


@pytest.fixture
def stack(settings: Settings) -> Iterator[Stack]:
    """Pairing is off (the default): neither route depends on `features.pairing`."""
    cfg = site_config(devices={"outdoor_th": {"hidden": True}})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", **H})
        feed(c, f"{T}/bridge/devices", bridge_devices())
        ingest = c.app.state.svc.transports  # type: ignore[attr-defined]
        names = {d["ieee_address"]: d["friendly_name"] for d in bridge_devices()}
        fake = FakeMaintenanceZ2M(ingest, names)
        ingest.connection("zigbee2mqtt").client = fake
        yield Stack(c, fake)


# ---------------------------------------------------------------- refusals (criterion 16)


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_admin_only(stack: Stack, user: str, action: str) -> None:
    assert stack.c.post(url(PLUG, action), headers={"X-Test-User": user}).status_code == 403
    assert stack.fake.sent == []


@pytest.mark.parametrize("action", ACTIONS)
def test_csrf_header_required(stack: Stack, action: str) -> None:
    del stack.c.headers["X-Requested-With"]
    assert stack.c.post(url(PLUG, action)).status_code == 403
    assert stack.fake.sent == []


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("device_id", ["nope", OUTDOOR, "Coordinator"])
def test_unknown_or_hidden_device(stack: Stack, device_id: str, action: str) -> None:
    """Not in the registry (the coordinator never is), or hidden: 404."""
    assert stack.c.post(url(device_id, action)).status_code == 404
    assert stack.fake.sent == []
    assert audits(stack.c) == []
    assert stack.events == []


@pytest.mark.parametrize("action", ACTIONS)
def test_device_not_in_zigbee2mqtts_list(stack: Stack, action: str) -> None:
    feed(
        stack.c,
        f"{T}/bridge/devices",
        [d for d in bridge_devices() if zigbee_id(d["ieee_address"]) != PLUG],
    )
    r = stack.c.post(url(PLUG, action))
    assert r.status_code == 409 and "device list" in r.json()["detail"]
    assert stack.fake.sent == []
    assert audits(stack.c) == []


# ---------------------------------------------------------------- criterion 1, 2


@pytest.mark.parametrize("action", ACTIONS)
def test_answers_at_once_with_a_pending_request(stack: Stack, action: str) -> None:
    stack.fake.silent = True
    r = stack.c.post(url(PLUG, action))
    assert r.status_code == 202, r.text
    req = r.json()
    assert (req["device"], req["action"], req["status"]) == (PLUG, action, "pending")
    assert req["ended"] is None and req["error"] is None
    assert isinstance(req["id"], str) and req["deadline"] is not None
    assert [t for t, _ in stack.requested()] == [f"{T}/bridge/request/device/{action}"]
    _, body = stack.requested()[0]
    assert set(body) == {"id", "transaction"} and body["id"] == ieee_of(PLUG)
    assert isinstance(body["transaction"], str)


@pytest.mark.parametrize("action", ACTIONS)
def test_ok_ends_the_request_ok(stack: Stack, action: str) -> None:
    # By friendly name too, which resolves to the same device.
    req = stack.c.post(url("greenhouse_plug", action)).json()
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["error"], ended["deadline"]) == ("ok", None, None)
    assert ended["ended"] is not None


@pytest.mark.parametrize(
    ("action", "setup", "text"),
    [
        (
            "interview",
            "unresponsive",
            f"Interview of 'greenhouse_plug' ({ieee_of(PLUG)}) failed: Error:",
        ),
        ("configure", "unresponsive", "Failed to configure (ZCL command timeout)"),
        ("configure", "not_configurable", "Device 'greenhouse_plug' cannot be configured"),
    ],
)
def test_an_error_ends_it_with_zigbee2mqtts_text(
    stack: Stack, action: str, setup: str, text: str
) -> None:
    getattr(stack.fake, setup).add(ieee_of(PLUG))
    r = stack.c.post(url(PLUG, action))
    assert r.status_code == 202
    ended = stack.ended(r.json()["id"])
    assert ended["status"] == "error" and ended["error"].startswith(text)


def test_an_error_without_text_says_request_failed(stack: Stack) -> None:
    stack.fake.silent = True
    req = stack.c.post(url(PLUG, "configure")).json()
    _, body = stack.requested()[0]
    answer = {"status": "error", "error": {"not": "a string"}, "transaction": body["transaction"]}
    feed(stack.c, f"{T}/bridge/response/device/configure", answer)
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["error"]) == ("error", "request failed")


@pytest.mark.parametrize("action", ACTIONS)
def test_no_answer_within_the_limit_ends_it_unknown(stack: Stack, action: str) -> None:
    stack.fake.silent = True
    stack.tracker.limit = 0.2
    req = stack.c.post(url(PLUG, action)).json()
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["error"]) == ("unknown", None)
    assert stack.svc.transports.running("zigbee2mqtt")._pending == {}
    # A late answer changes nothing.
    _, body = stack.requested()[0]
    feed(
        stack.c,
        f"{T}/bridge/response/device/{action}",
        {"status": "ok", "data": {"id": PLUG}, "transaction": body["transaction"]},
    )
    assert stack.one(req["id"])["status"] == "unknown"


def test_limit_default(stack: Stack) -> None:
    """Ten minutes: ADR-0023 asks for minutes, set generously."""
    assert stack.tracker.limit == 600.0
    assert stack.tracker.keep_ended == 300.0


# ---------------------------------------------------------------- criterion 3


@pytest.mark.parametrize("action", ACTIONS)
def test_another_requests_answer_is_ignored(stack: Stack, action: str) -> None:
    stack.tracker.limit = 0.3
    stack.fake.foreign = True
    req = stack.c.post(url(PLUG, action)).json()
    assert stack.ended(req["id"])["status"] == "unknown"


@pytest.mark.parametrize("action", ACTIONS)
def test_an_answer_during_the_publish_is_not_lost(stack: Stack, action: str) -> None:
    stack.fake.during = True
    r = stack.c.post(url(PLUG, action))
    assert r.status_code == 202 and r.json()["status"] == "pending"
    assert stack.ended(r.json()["id"])["status"] == "ok"


# ---------------------------------------------------------------- criterion 4


@pytest.mark.parametrize(("first", "second"), [(a, b) for a in ACTIONS for b in ACTIONS])
def test_a_second_request_while_one_is_pending_is_refused(
    stack: Stack, first: str, second: str
) -> None:
    stack.fake.silent = True
    assert stack.c.post(url(PLUG, first)).status_code == 202
    r = stack.c.post(url(PLUG, second))
    assert r.status_code == 409
    assert r.json()["detail"] == (
        "Zigbee2MQTT is still working on a re-interview or reconfigure of this device: wait "
        "for it to finish."
    )
    assert len(stack.requested()) == 1
    assert len(audits(stack.c)) == 1
    # Another device is not held up.
    assert stack.c.post(url(SENSOR, second)).status_code == 202


def test_a_request_after_the_first_has_ended_is_sent(stack: Stack) -> None:
    first = stack.c.post(url(PLUG, "interview")).json()
    stack.ended(first["id"])
    assert stack.c.post(url(PLUG, "interview")).status_code == 202
    assert len(stack.requested()) == 2


def test_two_at_once_for_one_device_send_one(stack: Stack) -> None:
    hold = stack.c.portal.call(asyncio.Event)  # type: ignore[union-attr]
    stack.fake.hold = hold
    stack.fake.silent = True
    first: dict[str, Any] = {}
    t = threading.Thread(target=lambda: first.update(r=stack.c.post(url(PLUG, "interview"))))
    t.start()
    wait(lambda: stack.fake.hold is None)  # the first is inside its publish
    second = stack.c.post(url(PLUG, "configure"))
    stack.c.portal.call(hold.set)  # type: ignore[union-attr]
    t.join(5)
    assert second.status_code == 409
    assert first["r"].status_code == 202
    assert len(stack.requested()) == 1


# ---------------------------------------------------------------- criterion 5, 6


@pytest.mark.parametrize("action", ACTIONS)
def test_mqtt_disconnected(stack: Stack, action: str) -> None:
    stack.svc.transports.connection("zigbee2mqtt").client = None
    assert stack.c.post(url(PLUG, action)).status_code == 503
    assert stack.requests() == [] and stack.events == []
    assert [(r["action"], r["target"]) for r in audits(stack.c)] == [(f"device.{action}", PLUG)]
    stack.svc.transports.connection("zigbee2mqtt").client = stack.fake
    assert stack.c.post(url(PLUG, action)).status_code == 202


@pytest.mark.parametrize("action", ACTIONS)
def test_a_publish_that_raises(stack: Stack, action: str) -> None:
    stack.fake.broken = True
    r = stack.c.post(url(PLUG, action))
    assert r.status_code == 503 and "MQTT publish failed" in r.json()["detail"]
    assert stack.requests() == [] and stack.events == []
    assert len(audits(stack.c)) == 1
    stack.fake.broken = False
    assert stack.c.post(url(PLUG, action)).status_code == 202


@pytest.mark.parametrize("action", ACTIONS)
def test_one_audit_entry_before_the_publish(stack: Stack, action: str) -> None:
    req = stack.c.post(url(PLUG, action)).json()
    stack.ended(req["id"])
    rows = audits(stack.c)
    assert [(r["actor"], r["action"], r["target"], r["detail"]) for r in rows] == [
        ("admin@example.com", f"device.{action}", PLUG, {})
    ]


def test_a_request_that_cannot_be_audited_is_not_sent(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(stack.svc.storage, "audit", broken)
    with pytest.raises(RuntimeError, match="database is locked"):
        stack.c.post(url(PLUG, "interview"))
    assert stack.fake.sent == [] and stack.events == []
    monkeypatch.undo()
    assert stack.c.post(url(PLUG, "interview")).status_code == 202


# ---------------------------------------------------------------- criterion 7, 8


def test_ended_requests_are_kept_then_dropped(stack: Stack) -> None:
    stack.tracker.keep_ended = 0.3
    req = stack.c.post(url(PLUG, "interview")).json()
    stack.ended(req["id"])
    time.sleep(0.5)
    assert stack.requests() == []


@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_list_is_for_admins_only(stack: Stack, user: str) -> None:
    r = stack.c.get("/api/v1/transports/zigbee2mqtt/maintenance", headers={"X-Test-User": user})
    assert r.status_code == 403


def test_list_refuses_an_unauthenticated_request(stack: Stack) -> None:
    assert (
        stack.c.get(
            "/api/v1/transports/zigbee2mqtt/maintenance", headers={"X-Test-User": ""}
        ).status_code
        == 401
    )


def test_list_is_newest_first_with_error_text_and_no_requester(stack: Stack) -> None:
    stack.fake.unresponsive.add(ieee_of(PLUG))
    a = stack.c.post(url(PLUG, "interview")).json()
    stack.ended(a["id"])
    b = stack.c.post(url(SENSOR, "configure")).json()
    items = stack.requests()
    assert [i["id"] for i in items] == [b["id"], a["id"]]
    assert items[1]["error"].startswith("Interview of 'greenhouse_plug'")
    assert set(items[0]) == {
        "id",
        "device",
        "action",
        "status",
        "created",
        "deadline",
        "ended",
        "error",
    }
    assert "admin@example.com" not in json.dumps(items)


def test_list_leaves_out_hidden_and_gone_devices(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.fake.silent = True
    stack.c.post(url(PLUG, "interview"))
    monkeypatch.setattr(stack.svc.registry.settings, "hidden", lambda d: d.id == PLUG)
    assert stack.requests() == []
    monkeypatch.undo()
    assert len(stack.requests()) == 1
    feed(
        stack.c,
        f"{T}/bridge/devices",
        [d for d in bridge_devices() if zigbee_id(d["ieee_address"]) != PLUG],
    )
    assert stack.requests() == []


def test_a_rename_while_pending_does_not_end_it(stack: Stack) -> None:
    stack.fake.silent = True
    req = stack.c.post(url(PLUG, "interview")).json()
    renamed = [
        {**d, "friendly_name": "plug_2"} if zigbee_id(d["ieee_address"]) == PLUG else d
        for d in bridge_devices()
    ]
    feed(stack.c, f"{T}/bridge/devices", renamed)
    assert stack.one(req["id"])["status"] == "pending"


# ---------------------------------------------------------------- criterion 9, 10


def test_each_change_publishes_an_event_without_error_text(stack: Stack) -> None:
    stack.fake.unresponsive.add(ieee_of(PLUG))
    req = stack.c.post(url(PLUG, "interview")).json()
    stack.ended(req["id"])
    mine = [e for e in stack.events if e["id"] == req["id"]]
    assert [e["status"] for e in mine] == ["pending", "error"]
    assert all("error" not in e for e in mine)
    assert "Interview of" not in json.dumps(stack.events)


def test_close_cancels_the_waits(stack: Stack) -> None:
    # The app's lifespan calls close() on shutdown (Behavior 8).
    stack.fake.silent = True
    task = stack.tracker.get(stack.c.post(url(PLUG, "interview")).json()["id"]).task

    async def close() -> None:
        stack.tracker.close()
        await asyncio.sleep(0)

    stack.c.portal.call(close)  # type: ignore[union-attr]
    assert task is not None and task.cancelled()


# ---------------------------------------------------------------- criterion 11


def test_pairing_routes_keep_their_timeout(settings: Settings) -> None:
    """Permit join and remove still wait `request_timeout` and say so as before."""
    cfg = site_config(features={"pairing": True})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", **H})
        feed(c, f"{T}/bridge/devices", bridge_devices())
        ingest = c.app.state.svc.transports  # type: ignore[attr-defined]
        fake = FakeMaintenanceZ2M(ingest, {})
        fake.silent = True
        ingest.connection("zigbee2mqtt").client = fake
        ingest.running("zigbee2mqtt").request_timeout = 0.05
        for r in (
            c.post("/api/v1/transports/zigbee2mqtt/permit-join", json={"time": 60}),
            c.delete(f"/api/v1/devices/{PLUG}"),
        ):
            assert r.status_code == 504
            assert r.json()["detail"] == "Zigbee2MQTT did not answer in time"


def test_pairing_routes_raise_their_publish_errors(settings: Settings) -> None:
    """A broker failing mid-publish still answers 503 for permit join, as before."""
    cfg = site_config(features={"pairing": True})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", **H})
        ingest = c.app.state.svc.transports  # type: ignore[attr-defined]
        fake = FakeMaintenanceZ2M(ingest, {})
        fake.broken = True
        ingest.connection("zigbee2mqtt").client = fake
        r = c.post("/api/v1/transports/zigbee2mqtt/permit-join", json={"time": 60})
        assert r.status_code == 503
        assert ingest.running("zigbee2mqtt")._pending == {}
