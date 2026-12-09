# SPDX-License-Identifier: Apache-2.0
"""Zigbee2MQTT's firmware updates: the status mapping, the two OTA requests and their answers.

Spec: docs/specs/firmware-updates.md, Behaviors 4 and 5, and the Threat model's refusals 6, 8
and 10. The core's side is in `app/tests/test_firmware.py`.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.transports import Capability, FirmwareStatus
from sensable.transports.zigbee2mqtt import transport as Z2M
from sensable.transports.zigbee2mqtt.catalog import ieee_of
from tests.conftest import HeaderVerifier, site_config

from .conftest import bridge_devices, feed
from .test_pairing import FakeZ2M

T = "zigbee2mqtt"
H = {"X-Requested-With": "sensable"}
PLUG = "zigbee:0x282c020000000003"
CHECK = f"{T}/bridge/request/device/ota_update/check"
UPDATE = f"{T}/bridge/request/device/ota_update/update"
NOTES = "1. Optimized power consumption to extend battery life.\n2. Addressed known issues."
SOURCE = (
    "https://raw.githubusercontent.com/Koenkk/zigbee-OTA/master/images/Sonoff/"
    "SN-TLSR8656-02B-01-v1.0.7.ota"
)
CAPTURED = {
    "installed_version": 4101,
    "latest_release_notes": NOTES,
    "latest_source": SOURCE,
    "latest_version": 4103,
    "state": "available",
}


def wait(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


class FakeOtaZ2M(FakeZ2M):
    """Also answers `device/ota_update/check` and `device/ota_update/update` as Zigbee2MQTT's
    `lib/extension/otaUpdate.ts` does: an id resolving to no device does not exist; a device
    that does not answer fails; on success a check answers `{"id", "update_available"}` and an
    update `{"id", "from", "to"}`. Every answer echoes the request's `transaction`."""

    def __init__(self, ingest: Any, names: dict[str, str]) -> None:
        super().__init__(ingest, names)
        self.found = True
        self.foreign = False  # answer under another request's transaction
        self.answer_with: dict[str, Any] | None = None  # answer this instead

    async def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        if self.foreign:
            payload = json.dumps({**json.loads(payload), "transaction": "someone-else"})
        await super().publish(topic, payload, qos)

    def _answer(self, req: str, body: dict[str, Any]) -> dict[str, Any]:
        if req not in ("device/ota_update/check", "device/ota_update/update"):
            return super()._answer(req, body)
        if self.answer_with is not None:
            return dict(self.answer_with)
        ieee = self._resolve(body.get("id", ""))
        if ieee is None:
            return {
                "data": {},
                "status": "error",
                "error": f"Device '{body.get('id')}' does not exist",
            }
        name = self.names[ieee]
        if ieee in self.unresponsive:
            return {
                "data": {"id": body["id"]},
                "status": "error",
                "error": f"Failed to check if update available for '{name}' "
                "(Device didn't respond to OTA request)",
            }
        if req == "device/ota_update/check":
            return {"data": {"id": body["id"], "update_available": self.found}, "status": "ok"}
        return {
            "data": {
                "id": body["id"],
                "from": {"file_version": 4101},
                "to": {"file_version": 4103},
            },
            "status": "ok",
        }


class Stack:
    def __init__(self, c: TestClient, fake: FakeOtaZ2M) -> None:
        self.c = c
        self.fake = fake
        self.svc: Any = c.app.state.svc  # type: ignore[attr-defined]
        self.z = self.svc.transports.running(T)

    def post(self, action: str, **kw: Any) -> Any:
        return self.c.post(f"/api/v1/devices/{PLUG}/firmware/{action}", **kw)

    def ended(self, request_id: str) -> dict[str, Any]:
        def one() -> dict[str, Any]:
            items = self.c.get("/api/v1/firmware/requests").json()
            return next(r for r in items if r["id"] == request_id)

        wait(lambda: one()["status"] != "pending")
        return one()

    def ota(self) -> list[tuple[str, dict[str, Any]]]:
        return [(t, b) for t, b in self.fake.sent if "/ota_update/" in t]

    def status(self, update: Any) -> FirmwareStatus | None:
        dev = self.svc.registry.by_id[PLUG]
        dev.state = {**dev.state, "update": update}
        out: FirmwareStatus | None = self.z.firmware(dev)
        return out


@pytest.fixture
def stack(settings: Settings) -> Iterator[Stack]:
    cfg = site_config(features={"firmware": True})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", **H})
        feed(c, f"{T}/bridge/devices", bridge_devices())
        ingest = c.app.state.svc.transports  # type: ignore[attr-defined]
        names = {d["ieee_address"]: d["friendly_name"] for d in bridge_devices()}
        fake = FakeOtaZ2M(ingest, names)
        ingest.connection(T).client = fake
        feed(c, f"{T}/greenhouse_plug", {"state": "ON", "update": CAPTURED})
        yield Stack(c, fake)


def test_zigbee2mqtt_offers_firmware() -> None:
    assert Capability.firmware in Z2M.capabilities


# ---------------------------------------------------------------- the mapping (criterion 2)


def test_the_captured_payload(stack: Stack) -> None:
    assert stack.status(CAPTURED) == FirmwareStatus(
        state="available",
        installed="4101",
        available="4103",
        progress=None,
        remaining=None,
        notes=NOTES,
        source=SOURCE,
    )


def test_a_reported_update_is_the_devices_status(stack: Stack) -> None:
    fw = stack.c.get(f"/api/v1/devices/{PLUG}").json()["firmware"]
    assert (fw["state"], fw["installed"], fw["available"], fw["source"]) == (
        "available",
        "4101",
        "4103",
        SOURCE,
    )


@pytest.mark.parametrize(
    ("raw", "state"),
    [
        ("idle", "current"),
        ("available", "available"),
        ("scheduled", "scheduled"),
        ("updating", "updating"),
    ],
)
def test_each_documented_state(stack: Stack, raw: str, state: str) -> None:
    got = stack.status({"state": raw, "installed_version": "1.0.7"})
    assert got is not None and got.state == state and got.installed == "1.0.7"


@pytest.mark.parametrize(
    "update",
    [
        None,
        "available",
        [],
        {},
        {"state": "failed"},
        {"state": None},
        {"state": 1},
        {"installed_version": 1},
    ],
)
def test_no_status_unless_a_known_state(stack: Stack, update: Any) -> None:
    assert stack.status(update) is None


def test_progress_and_remaining_while_updating(stack: Stack) -> None:
    got = stack.status({"state": "updating", "progress": 37.25, "remaining": 239.6})
    assert got is not None and (got.progress, got.remaining) == (37.25, 240)
    got = stack.status({"state": "updating", "progress": 150, "remaining": -3})
    assert got is not None and (got.progress, got.remaining) == (100, 0)
    got = stack.status({"state": "updating", "progress": -5})
    assert got is not None and got.progress == 0
    # Kept only while updating.
    got = stack.status({"state": "available", "progress": 50, "remaining": 10})
    assert got is not None and (got.progress, got.remaining) == (None, None)


@pytest.mark.parametrize(
    "bad",
    [True, False, math.nan, math.inf, -math.inf, {"v": 1}, [1]],
)
def test_threat_10_a_wrong_type_reads_as_null(stack: Stack, bad: Any) -> None:
    got = stack.status(
        {
            "state": "updating",
            "installed_version": bad,
            "latest_version": bad,
            "progress": bad,
            "remaining": bad,
            "latest_release_notes": bad,
            "latest_source": bad,
        }
    )
    assert got == FirmwareStatus(
        state="updating",
        installed=None,
        available=None,
        progress=None,
        remaining=None,
        notes=None,
        source=None,
    )


def test_threat_10_numbers_are_not_text(stack: Stack) -> None:
    got = stack.status({"state": "available", "latest_release_notes": 5, "latest_source": 5})
    assert got is not None and (got.notes, got.source) == (None, None)
    got = stack.status({"state": "updating", "progress": "50", "remaining": "10"})
    assert got is not None and (got.progress, got.remaining) == (None, None)


def test_threat_10_long_text_is_cut(stack: Stack) -> None:
    got = stack.status(
        {
            "state": "available",
            "installed_version": "v" * 100,
            "latest_version": 10**80,
            "latest_release_notes": "n" * 5000,
            "latest_source": "https://" + "s" * 5000,
        }
    )
    assert got is not None
    assert got.installed == "v" * 64
    assert got.available == str(10**80)[:64]
    assert got.notes == "n" * 2000
    assert got.source is not None and len(got.source) == 2000


# ---------------------------------------------------------------- the requests (criterion 3)


@pytest.mark.parametrize(("action", "topic"), [("check", CHECK), ("update", UPDATE)])
def test_each_request_sends_only_the_id_and_transaction(
    stack: Stack, action: str, topic: str
) -> None:
    r = stack.post(action, json={"url": "https://evil.example/fw.ota", "hex": "00", "id": "x"})
    assert r.status_code == 202, r.text
    ((sent, body),) = stack.ota()
    assert sent == topic
    assert set(body) == {"id", "transaction"}
    assert body["id"] == ieee_of(PLUG) and isinstance(body["transaction"], str)


def test_a_check_ends_with_what_it_found(stack: Stack) -> None:
    req = stack.post("check").json()
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["update_available"]) == ("ok", True)
    stack.fake.found = False
    req = stack.post("check").json()
    assert stack.ended(req["id"])["update_available"] is False


def test_a_check_without_a_boolean_found(stack: Stack) -> None:
    stack.fake.answer_with = {"data": {"update_available": "yes"}, "status": "ok"}
    req = stack.post("check").json()
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["update_available"]) == ("ok", None)


def test_an_update_ends_ok(stack: Stack) -> None:
    req = stack.post("update").json()
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["error"]) == ("ok", None)


@pytest.mark.parametrize("action", ["check", "update"])
def test_an_error_ends_it_with_zigbee2mqtts_text(stack: Stack, action: str) -> None:
    stack.fake.unresponsive.add(ieee_of(PLUG))
    req = stack.post(action).json()
    ended = stack.ended(req["id"])
    assert ended["status"] == "error"
    assert ended["error"] == (
        "Failed to check if update available for 'greenhouse_plug' "
        "(Device didn't respond to OTA request)"
    )


def test_an_errors_text_is_cut(stack: Stack) -> None:
    stack.fake.answer_with = {"data": {}, "status": "error", "error": "x" * 5000}
    req = stack.post("check").json()
    assert stack.ended(req["id"])["error"] == "x" * 2000


def test_an_error_without_text_says_request_failed(stack: Stack) -> None:
    stack.fake.answer_with = {"data": {}, "status": "error", "error": {"not": "text"}}
    req = stack.post("check").json()
    assert stack.ended(req["id"])["error"] == "request failed"


def test_threat_8_another_requests_answer_is_ignored(stack: Stack) -> None:
    stack.svc.firmware.limits = {"check": 0.3, "update": 0.3}
    stack.fake.foreign = True
    req = stack.post("check").json()
    assert stack.ended(req["id"])["status"] == "unknown"


def test_a_late_answer_is_ignored(stack: Stack) -> None:
    stack.svc.firmware.limits = {"check": 0.2, "update": 0.2}
    stack.fake.silent = True
    req = stack.post("check").json()
    assert stack.ended(req["id"])["status"] == "unknown"
    ((_, body),) = stack.ota()
    feed(
        stack.c,
        f"{T}/bridge/response/device/ota_update/check",
        {"status": "ok", "data": {"update_available": True}, "transaction": body["transaction"]},
    )
    stack.c.portal.call(asyncio.sleep, 0.05)
    assert stack.ended(req["id"])["status"] == "unknown"
