# SPDX-License-Identifier: Apache-2.0
"""Firmware updates through the transport contract, driven through the bench transport.

Spec: docs/specs/firmware-updates.md. The Zigbee2MQTT side is in that transport's
`tests/test_firmware.py`.
"""

from __future__ import annotations

import asyncio
import functools
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable.alerts import AlertEvent
from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.push import render
from sensable.storage.tables import audit_log
from sensable.transports import Capability, FirmwareAnswer, FirmwareStatus

from .conftest import HeaderVerifier, make_settings, site_config
from .transports import ID, TRANSPORTS, FakeClient, devices, listed, report, seen

H = {"X-Requested-With": "sensable"}
ADMIN = "admin@example.com"
VIEWER = "viewer@example.com"
OPERATOR = "op@example.com"
GH = ID["greenhouse_th"]
OUTDOOR = ID["outdoor_th"]
PLUG = ID["greenhouse_plug"]
SPARE = "spare:0x00000000000000f1"
ACTIONS = ["check", "update"]
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)
ON = {"firmware": True}

AVAILABLE = {"state": "available", "installed": "4101", "available": "4103"}
CURRENT = {"state": "current", "installed": "4103"}


def url(device_id: str, action: str) -> str:
    return f"/api/v1/devices/{device_id}/firmware/{action}"


def wait(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


def config(**over: Any) -> SiteConfig:
    """Outdoor hidden; firmware on unless ``features`` says otherwise."""
    base: dict[str, Any] = {
        "devices": {
            "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
            "outdoor_th": {"location": "porch", "label": "Outdoor", "hidden": True},
            "greenhouse_plug": {"location": "greenhouse"},
        },
        "features": ON,
    }
    base.update(over)
    return site_config(**base)


class Stack:
    def __init__(self, c: TestClient) -> None:
        self.c = c
        self.svc: Any = c.app.state.svc  # type: ignore[attr-defined]
        self.bench = self.svc.transports.running("bench")
        self.mqtt = FakeClient()
        self.svc.transports.connection("bench").client = self.mqtt
        self.events: list[tuple[str, dict[str, Any]]] = []
        publish = self.svc.bus.publish

        def spy(event: str, data: dict[str, Any]) -> None:
            if event in ("firmware", "firmware-request"):
                self.events.append((event, json.loads(json.dumps(data, default=str))))
            publish(event, data)

        self.svc.bus.publish = spy

    # ------------------------------------------------------------------ helpers
    def status(self, device_id: str, fw: dict[str, Any] | None, at: datetime | None = None) -> None:
        report(self.c, device_id, {"firmware": fw}, at=at)

    def post(self, device_id: str, action: str, **kw: Any) -> Any:
        return self.c.post(url(device_id, action), **kw)

    def answer(self, index: int, **fields: Any) -> None:
        ans = FirmwareAnswer(
            ok=fields.get("ok", True),
            error=fields.get("error"),
            update_available=fields.get("update_available"),
        )
        self.c.portal.call(self.bench.answer, index, ans)

    def requests(self, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
        r = self.c.get("/api/v1/firmware/requests", headers=headers or {})
        assert r.status_code == 200, r.text
        out: list[dict[str, Any]] = r.json()
        return out

    def one(self, request_id: str) -> dict[str, Any]:
        return next(r for r in self.requests() if r["id"] == request_id)

    def ended(self, request_id: str) -> dict[str, Any]:
        wait(lambda: self.one(request_id)["status"] != "pending")
        return self.one(request_id)

    def published(self) -> list[str]:
        return [t for t, _ in self.mqtt.sent if "/firmware/" in t]

    def audits(self) -> list[dict[str, Any]]:
        async def rows() -> list[dict[str, Any]]:
            async with self.svc.storage.engine.connect() as conn:
                res = await conn.execute(
                    select(audit_log)
                    .where(audit_log.c.action.like("device.firmware%"))
                    .order_by(audit_log.c.id)
                )
                return [dict(r._mapping) for r in res]

        out: list[dict[str, Any]] = self.c.portal.call(rows)
        return out

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [d for e, d in self.events if e == kind]


@contextmanager
def running(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[Stack]:
    app = create_app(
        settings,
        cfg or config(),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": ADMIN, **H})
        devices(c)
        yield Stack(c)


@pytest.fixture
def stack(settings: Settings) -> Iterator[Stack]:
    with running(settings) as s:
        s.status(PLUG, AVAILABLE)
        yield s


# ---------------------------------------------------------------- the contract (criterion 1)


def test_the_contract_names_the_capability_and_the_status_shape() -> None:
    assert Capability.firmware.value == "firmware"
    fields = [f for f in FirmwareStatus.__dataclass_fields__]
    assert fields == [
        "state",
        "installed",
        "available",
        "progress",
        "remaining",
        "notes",
        "source",
    ]
    with pytest.raises(AttributeError):
        FirmwareStatus(**dict.fromkeys(fields)).state = "current"  # type: ignore[misc]
    assert FirmwareAnswer(ok=False, error="x", update_available=None).error == "x"


# ---------------------------------------------------------------- refusals (criterion 5, threat 1-5)


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("user", [VIEWER, OPERATOR])
def test_refusal_admins_only(stack: Stack, user: str, action: str) -> None:
    r = stack.post(PLUG, action, headers={"X-Test-User": user})
    assert r.status_code == 403
    assert stack.published() == [] and stack.audits() == []


@pytest.mark.parametrize("action", ACTIONS)
def test_refusal_flag_off_comes_before_the_device(settings: Settings, action: str) -> None:
    with running(settings, config(features={"firmware": False})) as s:
        r = s.post("bench:nope", action)
        assert r.status_code == 403
        assert r.json()["detail"] == "firmware updates are disabled (features.firmware)"


@pytest.mark.parametrize("action", ACTIONS)
def test_refusal_flag_off(settings: Settings, action: str) -> None:
    with running(settings, config(features={"firmware": False})) as s:
        s.status(PLUG, AVAILABLE)
        r = s.post(PLUG, action)
        assert r.status_code == 403
        assert r.json()["detail"] == "firmware updates are disabled (features.firmware)"
        assert s.published() == [] and s.audits() == []


def test_the_flag_is_off_by_default(settings: Settings) -> None:
    with running(settings, site_config()) as s:
        s.status(PLUG, AVAILABLE)
        assert s.post(PLUG, "check").status_code == 403
        assert s.c.get("/api/v1/site").json()["features"]["firmware"] is False


@pytest.mark.parametrize("action", ACTIONS)
def test_refusal_csrf(stack: Stack, action: str) -> None:
    del stack.c.headers["X-Requested-With"]
    assert stack.post(PLUG, action).status_code == 403
    assert stack.published() == [] and stack.audits() == []


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("device_id", ["nope", OUTDOOR])
def test_refusal_unknown_or_hidden(stack: Stack, device_id: str, action: str) -> None:
    stack.status(OUTDOOR, AVAILABLE)
    assert stack.post(device_id, action).status_code == 404
    assert stack.published() == [] and stack.audits() == [] and stack.of("firmware-request") == []


@pytest.mark.parametrize("action", ACTIONS)
def test_refusal_a_transport_without_firmware(tmp_path: Any, request: Any, action: str) -> None:
    settings = make_settings(tmp_path, request, ["bench", "bench_other"])
    with running(settings) as s:
        seen(s.c, SPARE, transport="bench_other")
        r = s.post(SPARE, action)
        assert r.status_code == 409 and "does not support firmware" in r.json()["detail"]
        assert s.published() == [] and s.audits() == []


@pytest.mark.parametrize("action", ACTIONS)
def test_refusal_not_in_the_transports_list(stack: Stack, action: str) -> None:
    listed(stack.c, [GH, OUTDOOR])
    r = stack.post(PLUG, action)
    assert r.status_code == 409
    assert r.json()["detail"] == "This device is not in its transport's device list"
    assert stack.published() == [] and stack.audits() == []


@pytest.mark.parametrize(
    ("fw", "text"),
    [
        (
            {"state": "updating", "installed": "1", "available": "2", "progress": 5},
            "This device is already updating",
        ),
        (
            {"state": "scheduled", "installed": "1", "available": "2"},
            "An update is already scheduled for this device",
        ),
        (CURRENT, "No update is available for this device: check first"),
        (None, "No update is available for this device: check first"),
    ],
)
def test_refusal_an_update_by_the_held_status(
    stack: Stack, fw: dict[str, Any] | None, text: str
) -> None:
    stack.status(PLUG, fw)
    r = stack.post(PLUG, "update")
    assert r.status_code == 409 and r.json()["detail"] == text
    assert stack.published() == [] and stack.audits() == []
    # A check is refused by no status.
    assert stack.post(PLUG, "check").status_code == 202


@pytest.mark.parametrize(("first", "second"), [(a, b) for a in ACTIONS for b in ACTIONS])
def test_refusal_a_pending_request(stack: Stack, first: str, second: str) -> None:
    assert stack.post(PLUG, first).status_code == 202
    r = stack.post(PLUG, second)
    assert r.status_code == 409
    assert r.json()["detail"] == (
        "A firmware check or update of this device is still running: wait for it to finish"
    )
    assert len(stack.published()) == 1 and len(stack.audits()) == 1
    # Another device is not held up.
    assert stack.post(GH, "check").status_code == 202


def test_two_at_once_for_one_device_send_one(stack: Stack) -> None:
    hold = stack.c.portal.call(asyncio.Event)
    held = HeldClient(hold)
    stack.svc.transports.connection("bench").client = held
    first: dict[str, Any] = {}
    t = threading.Thread(target=lambda: first.update(r=stack.post(PLUG, "check")))
    t.start()
    wait(lambda: held.waiting)
    second = stack.post(PLUG, "update")
    stack.c.portal.call(hold.set)
    t.join(5)
    assert second.status_code == 409
    assert first["r"].status_code == 202
    assert len(held.sent) == 1


class HeldClient(FakeClient):
    """Its publishes wait for ``hold``."""

    def __init__(self, hold: asyncio.Event) -> None:
        super().__init__()
        self.hold = hold
        self.waiting = False

    async def publish(self, topic: str, payload: str | bytes, qos: int = 0) -> None:
        self.waiting = True
        await self.hold.wait()
        await super().publish(topic, payload, qos)


def test_refusal_a_body_is_ignored(stack: Stack) -> None:
    """Threat 6, at the core: nothing of the body reaches the transport."""
    body = {"url": "https://evil.example/fw.ota", "hex": "00"}
    assert stack.c.post(url(PLUG, "update"), json=body).status_code == 202
    assert stack.mqtt.sent == [("bench/greenhouse_plug/firmware/update", {})]


# ---------------------------------------------------------------- sending (criterion 6)


@pytest.mark.parametrize("action", ACTIONS)
def test_answers_at_once_with_a_pending_request(stack: Stack, action: str) -> None:
    r = stack.post(PLUG, action)
    assert r.status_code == 202, r.text
    req = r.json()
    assert (req["device"], req["action"], req["status"]) == (PLUG, action, "pending")
    assert req["ended"] is None and req["error"] is None and req["deadline"] is not None
    assert isinstance(req["id"], str) and req["created"] is not None
    assert stack.published() == [f"bench/greenhouse_plug/firmware/{action}"]


@pytest.mark.parametrize(
    ("action", "detail"), [("check", {}), ("update", {"from": "4101", "to": "4103"})]
)
def test_one_audit_entry_before_the_publish(
    stack: Stack, action: str, detail: dict[str, Any]
) -> None:
    order: list[str] = []
    audit = stack.svc.storage.audit

    async def spy_audit(*args: Any, **kw: Any) -> Any:
        order.append("audit")
        return await audit(*args, **kw)

    publish = stack.mqtt.publish

    async def spy_publish(*args: Any, **kw: Any) -> None:
        order.append("publish")
        await publish(*args, **kw)

    stack.svc.storage.audit = spy_audit
    stack.mqtt.publish = spy_publish  # type: ignore[method-assign]
    assert stack.post(PLUG, action).status_code == 202
    assert order == ["audit", "publish"]
    rows = stack.audits()
    assert [(r["actor"], r["action"], r["target"], r["detail"]) for r in rows] == [
        (ADMIN, f"device.firmware_{action}", PLUG, detail)
    ]


@pytest.mark.parametrize("action", ACTIONS)
def test_mqtt_disconnected_is_503_and_records_nothing(stack: Stack, action: str) -> None:
    stack.svc.transports.connection("bench").client = None
    r = stack.post(PLUG, action)
    assert r.status_code == 503
    assert stack.requests() == [] and stack.of("firmware-request") == []
    assert len(stack.audits()) == 1
    # The device is released.
    stack.svc.transports.connection("bench").client = stack.mqtt
    assert stack.post(PLUG, action).status_code == 202


def test_a_request_that_cannot_be_audited_is_not_sent(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(stack.svc.storage, "audit", broken)
    with pytest.raises(RuntimeError, match="database is locked"):
        stack.post(PLUG, "check")
    assert stack.published() == [] and stack.of("firmware-request") == []
    monkeypatch.undo()
    assert stack.post(PLUG, "check").status_code == 202


# ---------------------------------------------------------------- how a request ends (criterion 6)


@pytest.mark.parametrize("action", ACTIONS)
def test_ok_ends_it_ok(stack: Stack, action: str) -> None:
    req = stack.post(PLUG, action).json()
    stack.answer(0, ok=True, update_available=True if action == "check" else None)
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["error"], ended["deadline"]) == ("ok", None, None)
    assert ended["ended"] is not None
    if action == "check":
        assert ended["update_available"] is True


@pytest.mark.parametrize("found", [True, False, None])
def test_a_check_carries_what_it_found(stack: Stack, found: bool | None) -> None:
    req = stack.post(PLUG, "check").json()
    stack.answer(0, ok=True, update_available=found)
    assert stack.ended(req["id"])["update_available"] is found


@pytest.mark.parametrize("action", ACTIONS)
def test_an_error_ends_it_with_the_text(stack: Stack, action: str) -> None:
    req = stack.post(PLUG, action).json()
    stack.answer(0, ok=False, error="Device didn't respond to OTA request")
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["error"]) == ("error", "Device didn't respond to OTA request")


@pytest.mark.parametrize("action", ACTIONS)
def test_no_answer_within_the_limit_ends_it_unknown(stack: Stack, action: str) -> None:
    stack.svc.firmware.limits = {"check": 0.2, "update": 0.2}
    req = stack.post(PLUG, action).json()
    ended = stack.ended(req["id"])
    assert (ended["status"], ended["error"]) == ("unknown", None)
    # A late answer changes nothing, and nothing is sent again.
    stack.answer(0, ok=True)
    time.sleep(0.1)
    assert stack.one(req["id"])["status"] == "unknown"
    assert len(stack.published()) == 1


def test_limits_and_holding_defaults(stack: Stack) -> None:
    assert stack.svc.firmware.limits == {"check": 600.0, "update": 10800.0}
    assert stack.svc.firmware.keep_ended == 3600.0


# ---------------------------------------------------------------- the list (criterion 7, threat 11, 12)


def test_ended_requests_are_kept_then_dropped(stack: Stack) -> None:
    stack.svc.firmware.keep_ended = 0.3
    req = stack.post(PLUG, "check").json()
    stack.answer(0)
    stack.ended(req["id"])
    time.sleep(0.5)
    assert stack.requests() == []


def test_the_list_is_newest_first_and_leaves_out_hidden_devices(stack: Stack) -> None:
    a = stack.post(PLUG, "check").json()
    b = stack.post(GH, "check").json()
    assert [r["id"] for r in stack.requests()] == [b["id"], a["id"]]
    assert stack.c.post("/api/v1/device-settings/import").status_code == 200
    hide = stack.c.patch(f"/api/v1/devices/{GH}/settings", json={"hidden": True})
    assert hide.status_code == 200, hide.text
    assert [r["id"] for r in stack.requests()] == [a["id"]]


def test_a_requests_shape(stack: Stack) -> None:
    stack.post(PLUG, "check")
    stack.answer(0, ok=False, error="boom")
    wait(lambda: stack.requests()[0]["status"] == "error")
    (req,) = stack.requests()
    assert set(req) == {
        "id",
        "device",
        "action",
        "status",
        "created",
        "deadline",
        "ended",
        "error",
        "update_available",
    }
    assert req["error"] == "boom"


@pytest.mark.parametrize("user", [VIEWER, OPERATOR])
def test_refusal_the_list_is_for_admins_only(stack: Stack, user: str) -> None:
    assert (
        stack.c.get("/api/v1/firmware/requests", headers={"X-Test-User": user}).status_code == 403
    )


def test_refusal_the_list_needs_a_signed_in_user(stack: Stack) -> None:
    r = stack.c.get("/api/v1/firmware/requests", headers={"X-Test-User": ""})
    assert r.status_code == 401


def test_every_change_is_announced_without_the_error_text(stack: Stack) -> None:
    req = stack.post(PLUG, "check").json()
    stack.answer(0, ok=False, error="secret-ish text")
    stack.ended(req["id"])
    events = stack.of("firmware-request")
    assert [e["status"] for e in events] == ["pending", "error"]
    assert all("error" not in e for e in events)
    assert all(e["id"] == req["id"] for e in events)


def test_a_restart_drops_every_request(settings: Settings) -> None:
    with running(settings) as s:
        s.status(PLUG, AVAILABLE)
        s.post(PLUG, "check")
    with running(settings) as s:
        assert s.requests() == []


# ---------------------------------------------------------------- the status (criterion 8)


def test_the_status_is_held_and_announced_only_on_a_change(stack: Stack) -> None:
    out = stack.c.get(f"/api/v1/devices/{PLUG}").json()["firmware"]
    assert out == {
        "state": "available",
        "installed": "4101",
        "available": "4103",
        "progress": None,
        "remaining": None,
        "notes": None,
        "source": None,
    }
    stack.events.clear()
    stack.status(PLUG, AVAILABLE)
    report(stack.c, PLUG, {"power": 3})
    assert stack.of("firmware") == []
    stack.status(PLUG, CURRENT)
    (ev,) = stack.of("firmware")
    assert ev["device"] == PLUG and ev["firmware"]["state"] == "current"
    stack.status(PLUG, None)
    assert stack.of("firmware")[-1] == {"device": PLUG, "firmware": None}


def test_a_republish_is_not_read(stack: Stack) -> None:
    stack.events.clear()
    report(stack.c, PLUG, {"firmware": CURRENT}, republish=True)
    assert stack.of("firmware") == []
    assert stack.c.get(f"/api/v1/devices/{PLUG}").json()["firmware"]["state"] == "available"


def test_every_role_sees_the_status(stack: Stack) -> None:
    for user in (VIEWER, OPERATOR):
        r = stack.c.get(f"/api/v1/devices/{PLUG}", headers={"X-Test-User": user})
        assert r.json()["firmware"]["state"] == "available"
        items = stack.c.get("/api/v1/devices", headers={"X-Test-User": user}).json()["items"]
        assert next(d for d in items if d["id"] == PLUG)["firmware"]["state"] == "available"
    assert stack.c.get(f"/api/v1/devices/{GH}").json()["firmware"] is None


def test_the_versions_are_kept_while_updating(stack: Stack) -> None:
    stack.status(PLUG, {"state": "updating", "progress": 37.5, "remaining": 240})
    fw = stack.c.get(f"/api/v1/devices/{PLUG}").json()["firmware"]
    assert (fw["state"], fw["installed"], fw["available"], fw["progress"], fw["remaining"]) == (
        "updating",
        "4101",
        "4103",
        37.5,
        240,
    )
    stack.status(PLUG, {"state": "current", "installed": "4103"})
    fw = stack.c.get(f"/api/v1/devices/{PLUG}").json()["firmware"]
    assert (fw["state"], fw["installed"], fw["available"]) == ("current", "4103", None)


def test_a_device_of_a_transport_without_firmware_holds_none(tmp_path: Any, request: Any) -> None:
    settings = make_settings(tmp_path, request, ["bench", "bench_other"])
    with running(settings) as s:
        seen(s.c, SPARE, transport="bench_other")
        report(s.c, SPARE, {"firmware": AVAILABLE}, transport="bench_other")
        assert s.c.get(f"/api/v1/devices/{SPARE}").json()["firmware"] is None
        assert s.of("firmware") == []


def test_the_status_survives_a_restart(settings: Settings) -> None:
    with running(settings) as s:
        s.status(PLUG, AVAILABLE)
    with running(settings) as s:
        assert s.c.get(f"/api/v1/devices/{PLUG}").json()["firmware"]["state"] == "available"
        r = s.post(PLUG, "update")
        assert r.status_code == 202, r.text


# ---------------------------------------------------------------- the flag (criterion 10)


def test_the_flag_is_a_feature(settings: Settings) -> None:
    with running(settings, config(features={})) as s:
        body = s.c.get("/api/v1/features").json()
        assert body["firmware"] is False and body["changed"]["firmware"] is None
        assert s.c.post("/api/v1/features/import").status_code == 200
        r = s.c.patch("/api/v1/features", json={"firmware": True})
        assert r.status_code == 200, r.text
        assert s.c.get("/api/v1/features").json()["firmware"] is True
        assert s.c.get("/api/v1/site").json()["features"]["firmware"] is True
        s.status(PLUG, AVAILABLE)
        assert s.post(PLUG, "check").status_code == 202
        assert s.c.patch("/api/v1/features", json={"firmware": "yes"}).status_code == 422


def test_a_stored_features_value_without_firmware_reads_false(settings: Settings) -> None:
    old = {"control": False, "pairing": True, "metrics": True}
    with running(settings, config(features={})) as s:
        save = functools.partial(
            s.svc.storage.save_features, old, [(ADMIN, "features.import", None, old)], switch=True
        )
        s.c.portal.call(save)
    with running(settings, config(features={})) as s:
        body = s.c.get("/api/v1/features").json()
        assert body["firmware"] is False and body["pairing"] is True
        assert body["changed"]["firmware"]["value"] is False


# ---------------------------------------------------------------- the alert (criterion 9)


def alerting(**over: Any) -> SiteConfig:
    """The firmware alert on in the file, no other alert, every device placed."""
    alerts = {"rules": [], "defaults": {"firmware_update": True}}
    alerts.update(over)
    return config(alerts=alerts)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    box = [T0]
    monkeypatch.setattr("sensable.alerts.utcnow", lambda: box[0])
    return box


def capture(s: Stack) -> list[AlertEvent]:
    """The firmware alert's events from now on."""
    events: list[AlertEvent] = []

    async def got(ev: AlertEvent) -> None:
        if ev.rule.id == "firmware-update":
            events.append(ev)

    s.svc.alerts.listeners = [got]
    return events


def fired(s: Stack, rule: str = "firmware-update") -> list[str]:
    return sorted(a["device_id"] for a in s.c.get("/api/v1/alerts").json() if a["rule_id"] == rule)


def test_the_alert_is_off_by_default(settings: Settings, clock: list[datetime]) -> None:
    with running(settings, config()) as s:
        s.status(PLUG, AVAILABLE, at=T0)
        assert fired(s) == []
        body = s.c.get("/api/v1/alerts/settings").json()
        assert body["settings"]["firmware_update"] == {"on": False, "severity": "info"}


def test_it_fires_on_available_and_resolves_on_anything_else(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        events = capture(s)
        s.status(PLUG, CURRENT, at=T0)
        s.status(PLUG, AVAILABLE, at=T0)
        assert fired(s) == [PLUG]
        assert [(e.kind, e.rule.id, e.rule.kind, e.severity, e.value) for e in events] == [
            ("fired", "firmware-update", "firmware", "info", None)
        ]
        s.status(PLUG, {"state": "updating", "progress": 1}, at=T0)
        assert fired(s) == []
        assert [e.kind for e in events] == ["fired", "resolved"]
        for fw in ({"state": "scheduled"}, CURRENT, None):
            s.status(PLUG, AVAILABLE, at=T0)
            s.status(PLUG, fw, at=T0)
            assert fired(s) == []


def test_it_sends_no_reminders(settings: Settings, clock: list[datetime]) -> None:
    with running(settings, alerting()) as s:
        s.c.patch("/api/v1/alerts/settings", json={"repeat": "1h"})
        events = capture(s)
        s.status(PLUG, AVAILABLE, at=T0)
        for hours in (2, 30, 24 * 9):
            clock[0] = T0 + timedelta(hours=hours)
            s.c.portal.call(s.svc.alerts.tick, clock[0])
        assert [e.kind for e in events] == ["fired"]


def test_nothing_once_its_acknowledgement_runs_out(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        events = capture(s)
        s.status(PLUG, AVAILABLE, at=T0)
        body = {"rule_id": "firmware-update", "device_id": PLUG, "for": "1h"}
        r = s.c.post("/api/v1/alerts/ack", json=body)
        assert r.status_code == 200, r.text
        clock[0] = T0 + timedelta(hours=3)
        s.c.portal.call(s.svc.alerts.tick, clock[0])
        clock[0] = T0 + timedelta(days=3)
        s.c.portal.call(s.svc.alerts.tick, clock[0])
        assert [e.kind for e in events] == ["fired"]


def test_a_hidden_device_raises_nothing(settings: Settings, clock: list[datetime]) -> None:
    with running(settings, alerting()) as s:
        s.status(OUTDOOR, AVAILABLE, at=T0)
        assert fired(s) == []


def test_an_unplaced_device_raises_nothing(settings: Settings, clock: list[datetime]) -> None:
    devs = {"greenhouse_th": {"location": "greenhouse"}, "greenhouse_plug": {}}
    cfg = config(alerts={"rules": [], "defaults": {"firmware_update": True}}, devices=devs)
    with running(settings, cfg) as s:
        assert s.c.post("/api/v1/locations/import").status_code == 200
        s.status(PLUG, AVAILABLE, at=T0)
        s.status(GH, AVAILABLE, at=T0)
        assert fired(s) == [GH]


def test_a_device_with_its_alerts_off_raises_nothing(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        s.c.post("/api/v1/alerts/import")
        r = s.c.patch(f"/api/v1/devices/{PLUG}/alerts", json={"off": True})
        assert r.status_code == 200, r.text
        s.status(PLUG, AVAILABLE, at=T0)
        assert fired(s) == []
        # Turning them back on raises it (a rescope).
        s.c.patch(f"/api/v1/devices/{PLUG}/alerts", json={"off": False})
        assert fired(s) == [PLUG]


def test_a_firing_alert_ends_when_its_device_is_hidden_and_returns_when_shown(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        assert s.c.post("/api/v1/device-settings/import").status_code == 200
        s.status(PLUG, AVAILABLE, at=T0)
        assert fired(s) == [PLUG]
        r = s.c.patch(f"/api/v1/devices/{PLUG}/settings", json={"hidden": True})
        assert r.status_code == 200, r.text
        assert fired(s) == []
        s.c.patch(f"/api/v1/devices/{PLUG}/settings", json={"hidden": False})
        assert fired(s) == [PLUG]


def test_a_firing_alert_ends_when_its_devices_alerts_are_turned_off(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        s.c.post("/api/v1/alerts/import")
        s.status(PLUG, AVAILABLE, at=T0)
        assert fired(s) == [PLUG]
        r = s.c.patch(f"/api/v1/devices/{PLUG}/alerts", json={"off": True})
        assert r.status_code == 200, r.text
        assert fired(s) == []


def test_a_removed_device_raises_nothing(settings: Settings, clock: list[datetime]) -> None:
    with running(settings, config()) as s:
        s.c.post("/api/v1/alerts/import")
        s.status(PLUG, AVAILABLE, at=T0)
        listed(s.c, [i for i in ID.values() if i != PLUG])
        events = capture(s)
        r = s.c.patch(
            "/api/v1/alerts/settings", json={"firmware_update": {"on": True, "severity": "info"}}
        )
        assert r.status_code == 200, r.text
        assert events == [] and fired(s) == []


def test_an_override_turns_it_on_with_its_own_severity(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, config()) as s:
        s.c.post("/api/v1/alerts/import")
        events = capture(s)
        r = s.c.put(
            f"/api/v1/devices/{PLUG}/alerts/firmware-update",
            json={"on": True, "severity": "warning"},
        )
        assert r.status_code == 200, r.text
        s.status(PLUG, AVAILABLE, at=T0)
        s.status(GH, AVAILABLE, at=T0)
        assert fired(s) == [PLUG]
        assert [(e.kind, e.severity) for e in events] == [("fired", "warning")]


def test_turning_it_on_raises_it_for_a_waiting_update(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, config()) as s:
        s.c.post("/api/v1/alerts/import")
        s.status(PLUG, AVAILABLE, at=T0)
        events = capture(s)
        r = s.c.patch(
            "/api/v1/alerts/settings", json={"firmware_update": {"on": True, "severity": "info"}}
        )
        assert r.status_code == 200, r.text
        assert fired(s) == [PLUG]
        # A second rescope does not raise it again.
        s.c.patch(
            "/api/v1/alerts/settings",
            json={"firmware_update": {"on": True, "severity": "warning"}},
            headers=H,
        )
        assert [e.kind for e in events] == ["fired"]
        s.c.patch(
            "/api/v1/alerts/settings", json={"firmware_update": {"on": False, "severity": "info"}}
        )
        assert fired(s) == []


def history(s: Stack) -> list[tuple[str, str]]:
    """The firmware alert's recorded events, oldest first: (device, kind)."""
    items = s.c.get("/api/v1/alert-events", params={"limit": 500}).json()["items"]
    return [
        (e["device_id"], e["kind"]) for e in reversed(items) if e["rule_id"] == "firmware-update"
    ]


def write_state(s: Stack, device_id: str, name: str, fw: dict[str, Any] | None) -> None:
    """Store the device's state behind the service's back, as a report while Sensable was down
    would have."""
    s.c.portal.call(
        functools.partial(
            s.svc.storage.record_state,
            device_id,
            name,
            T0,
            {"firmware": fw},
            [],
            {"firmware": fw},
            transport="bench",
            listed=False,
        )
    )


def test_the_settling_at_start_leaves_a_firing_alert_alone(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        s.status(PLUG, AVAILABLE, at=T0)
    with running(settings, alerting()) as s:
        assert fired(s) == [PLUG]
        assert history(s) == [(PLUG, "fired")]


def test_the_settling_at_start_resolves_an_alert_whose_update_went_away(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        s.status(PLUG, AVAILABLE, at=T0)
        write_state(s, PLUG, "greenhouse_plug", CURRENT)
    with running(settings, alerting()) as s:
        assert fired(s) == []
        assert history(s) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_the_settling_at_start_fires_for_a_waiting_update(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, alerting()) as s:
        write_state(s, PLUG, "greenhouse_plug", AVAILABLE)
    with running(settings, alerting()) as s:
        assert fired(s) == [PLUG]
        assert history(s) == [(PLUG, "fired")]


def test_the_override_is_offered_only_for_a_firmware_transport(
    tmp_path: Any, request: Any, clock: list[datetime]
) -> None:
    settings = make_settings(tmp_path, request, ["bench", "bench_other"])
    with running(settings, alerting()) as s:
        s.c.post("/api/v1/alerts/import")
        seen(s.c, SPARE, transport="bench_other")
        rules = [r["id"] for r in s.c.get(f"/api/v1/devices/{PLUG}/alerts").json()["rules"]]
        builtins = [r for r in rules if r in ("offline", "stale", "battery-low", "firmware-update")]
        assert builtins[-1] == "firmware-update"
        spare = [r["id"] for r in s.c.get(f"/api/v1/devices/{SPARE}/alerts").json()["rules"]]
        assert "firmware-update" not in spare
        r = s.c.put(f"/api/v1/devices/{SPARE}/alerts/firmware-update", json={"on": True})
        assert r.status_code == 409
        assert r.json()["detail"] == "This device's transport has no firmware updates"
        r = s.c.put(
            f"/api/v1/devices/{PLUG}/alerts/firmware-update",
            json={"on": False, "severity": "warning"},
            headers=H,
        )
        assert r.status_code == 200, r.text
        s.status(PLUG, AVAILABLE, at=T0)
        assert fired(s) == []


def test_alert_rules_lists_it_while_on(settings: Settings, clock: list[datetime]) -> None:
    with running(settings, config()) as s:
        s.c.post("/api/v1/alerts/import")
        ids = [r["id"] for r in s.c.get("/api/v1/alert-rules").json()]
        assert "firmware-update" not in ids
        s.c.patch(
            "/api/v1/alerts/settings", json={"firmware_update": {"on": True, "severity": "info"}}
        )
        ids = [r["id"] for r in s.c.get("/api/v1/alert-rules").json()]
        assert "firmware-update" in ids


def test_the_switch_imports_the_files_default(settings: Settings, clock: list[datetime]) -> None:
    with running(settings, alerting()) as s:
        preview = s.c.get("/api/v1/alerts/import").json()
        assert preview["settings"]["firmware_update"] == {"on": True, "severity": "info"}
        s.c.post("/api/v1/alerts/import")
        assert (
            s.c.get("/api/v1/alerts/settings").json()["settings"]["firmware_update"]["on"] is True
        )


def test_stored_settings_without_it_read_the_defaults(
    settings: Settings, clock: list[datetime]
) -> None:
    with running(settings, config()) as s:
        s.c.post("/api/v1/alerts/import")
        stored, rules = s.c.portal.call(s.svc.storage.load_alerts)
        stored.pop("firmware_update")
        save = functools.partial(s.svc.storage.save_alerts, stored, rules, audits=[])
        s.c.portal.call(save)
    with running(settings, config()) as s:
        assert s.c.get("/api/v1/alerts/settings").json()["settings"]["firmware_update"] == {
            "on": False,
            "severity": "info",
        }


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("fired", "Greenhouse sensor (Greenhouse): a firmware update is available."),
        ("resolved", "Greenhouse sensor (Greenhouse): no firmware update is waiting now."),
    ],
)
def test_the_push_text(settings: Settings, clock: list[datetime], kind: str, text: str) -> None:
    with running(settings, alerting()) as s:
        events = capture(s)
        s.status(GH, AVAILABLE, at=T0)
        s.status(GH, CURRENT, at=T0)
        ev = next(e for e in events if e.kind == kind)
        assert text in render(ev, "celsius")["body"]
