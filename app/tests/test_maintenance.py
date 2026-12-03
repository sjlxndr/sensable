# SPDX-License-Identifier: Apache-2.0
"""Re-interview and reconfigure from the UI (docs/specs/z2m-maintenance.md)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from zbui.api.app import create_app
from zbui.config import Settings

from .conftest import HeaderVerifier, bridge_devices, feed, site_config
from .test_pairing import FakeZ2M, audits

T = "zigbee2mqtt"
H = {"X-Requested-With": "zbui"}
PLUG = "0x282c020000000003"
SENSOR = "0xa4c1380000000001"
OUTDOOR = "0xa4c1380000000002"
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

    async def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        if self.foreign:
            body = json.loads(payload)
            payload = json.dumps({**body, "transaction": "someone-else"})
        await super().publish(topic, payload, qos)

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
    return f"/api/v1/devices/{device_id}/{action}"


@pytest.fixture
def z2m(settings: Settings) -> Iterator[tuple[TestClient, FakeMaintenanceZ2M]]:
    """Pairing is off (the default): neither route depends on `features.pairing`."""
    cfg = site_config(devices={"outdoor_th": {"hidden": True}})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://zbui.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", **H})
        feed(c, f"{T}/bridge/devices", bridge_devices())
        ingest = c.app.state.svc.ingest  # type: ignore[attr-defined]
        names = {d["ieee_address"]: d["friendly_name"] for d in bridge_devices()}
        fake = FakeMaintenanceZ2M(ingest, names)
        ingest.client = fake
        yield c, fake


# ---------------------------------------------------------------- refusals


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_admin_only(z2m: tuple[TestClient, FakeMaintenanceZ2M], user: str, action: str) -> None:
    c, fake = z2m
    assert c.post(url(PLUG, action), headers={"X-Test-User": user}).status_code == 403
    assert fake.sent == []


@pytest.mark.parametrize("action", ACTIONS)
def test_csrf_header_required(z2m: tuple[TestClient, FakeMaintenanceZ2M], action: str) -> None:
    c, fake = z2m
    del c.headers["X-Requested-With"]
    assert c.post(url(PLUG, action)).status_code == 403
    assert fake.sent == []


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("device_id", ["nope", OUTDOOR, "Coordinator"])
def test_unknown_or_hidden_device(
    z2m: tuple[TestClient, FakeMaintenanceZ2M], device_id: str, action: str
) -> None:
    """Not in the registry (the coordinator never is), or hidden: 404."""
    c, fake = z2m
    assert c.post(url(device_id, action)).status_code == 404
    assert fake.sent == []
    assert audits(c) == []


@pytest.mark.parametrize("action", ACTIONS)
def test_device_not_in_zigbee2mqtts_list(
    z2m: tuple[TestClient, FakeMaintenanceZ2M], action: str
) -> None:
    c, fake = z2m
    feed(c, f"{T}/bridge/devices", [d for d in bridge_devices() if d["ieee_address"] != PLUG])
    r = c.post(url(PLUG, action))
    assert r.status_code == 409 and "device list" in r.json()["detail"]
    assert fake.sent == []
    assert audits(c) == []


# ---------------------------------------------------------------- behavior


@pytest.mark.parametrize("action", ACTIONS)
def test_success(z2m: tuple[TestClient, FakeMaintenanceZ2M], action: str) -> None:
    c, fake = z2m
    r = c.post(url(PLUG, action))
    assert r.status_code == 204, r.text
    # By friendly name too, which resolves to the same device.
    assert c.post(url("greenhouse_th", action)).status_code == 204
    assert [t for t, _ in fake.sent] == [f"{T}/bridge/request/device/{action}"] * 2
    bodies = [{k: v for k, v in b.items() if k != "transaction"} for _, b in fake.sent]
    assert bodies == [{"id": PLUG}, {"id": SENSOR}]
    assert all(isinstance(b["transaction"], str) for _, b in fake.sent)
    rows = audits(c)
    assert [(r["actor"], r["action"], r["target"], r["detail"]) for r in rows] == [
        ("admin@example.com", f"device.{action}", PLUG, {"result": "ok"}),
        ("admin@example.com", f"device.{action}", SENSOR, {"result": "ok"}),
    ]


@pytest.mark.parametrize(
    ("action", "setup", "text"),
    [
        ("interview", "unresponsive", f"Interview of 'greenhouse_plug' ({PLUG}) failed: Error:"),
        ("configure", "unresponsive", "Failed to configure (ZCL command timeout)"),
        ("configure", "not_configurable", "Device 'greenhouse_plug' cannot be configured"),
    ],
)
def test_zigbee2mqtt_error_is_passed_through(
    z2m: tuple[TestClient, FakeMaintenanceZ2M], action: str, setup: str, text: str
) -> None:
    c, fake = z2m
    getattr(fake, setup).add(PLUG)
    r = c.post(url(PLUG, action))
    assert r.status_code == 502
    assert r.json()["detail"].startswith(f"Zigbee2MQTT: {text}")
    assert [(r["action"], r["detail"]) for r in audits(c)] == [
        (f"device.{action}", {"result": "error"})
    ]


@pytest.mark.parametrize("action", ACTIONS)
def test_no_answer_times_out(z2m: tuple[TestClient, FakeMaintenanceZ2M], action: str) -> None:
    c, fake = z2m
    fake.silent = True
    ingest = c.app.state.svc.ingest  # type: ignore[attr-defined]
    ingest.maintenance_timeout = 0.05
    r = c.post(url(PLUG, action))
    assert r.status_code == 504
    assert r.json()["detail"] == (
        "Zigbee2MQTT did not answer within 0.05 s and may still be working on it: wait for it "
        "to finish before trying again. A battery device may be asleep. After upgrading zbui, "
        "run ./zbui build then ./zbui up so the broker allows the request."
    )
    assert [r["detail"]["result"] for r in audits(c)] == ["timeout"]
    assert ingest._pending == {}


def test_maintenance_timeout_default(z2m: tuple[TestClient, FakeMaintenanceZ2M]) -> None:
    """25 s, under Pomerium's 30 s default route timeout."""
    c, _ = z2m
    assert c.app.state.svc.ingest.maintenance_timeout == 25.0  # type: ignore[attr-defined]


@pytest.mark.parametrize("action", ACTIONS)
def test_another_requests_answer_is_ignored(
    z2m: tuple[TestClient, FakeMaintenanceZ2M], action: str
) -> None:
    c, fake = z2m
    c.app.state.svc.ingest.maintenance_timeout = 0.2  # type: ignore[attr-defined]
    fake.foreign = True
    assert c.post(url(PLUG, action)).status_code == 504
    assert [r["detail"]["result"] for r in audits(c)] == ["timeout"]


@pytest.mark.parametrize("action", ACTIONS)
def test_mqtt_disconnected(z2m: tuple[TestClient, FakeMaintenanceZ2M], action: str) -> None:
    c, _ = z2m
    c.app.state.svc.ingest.client = None  # type: ignore[attr-defined]
    assert c.post(url(PLUG, action)).status_code == 503
    assert audits(c) == []


def test_pairing_routes_keep_their_timeout(settings: Settings) -> None:
    """Permit join and remove still wait `request_timeout` and say so as before."""
    cfg = site_config(features={"pairing": True})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://zbui.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", **H})
        feed(c, f"{T}/bridge/devices", bridge_devices())
        ingest = c.app.state.svc.ingest  # type: ignore[attr-defined]
        fake = FakeMaintenanceZ2M(ingest, {})
        fake.silent = True
        ingest.client = fake
        ingest.request_timeout = 0.05
        ingest.maintenance_timeout = 60.0
        for r in (
            c.post("/api/v1/bridge/permit-join", json={"time": 60}),
            c.delete(f"/api/v1/devices/{PLUG}"),
        ):
            assert r.status_code == 504
            assert r.json()["detail"] == "Zigbee2MQTT did not answer in time"
