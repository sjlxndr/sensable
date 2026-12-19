# SPDX-License-Identifier: Apache-2.0
"""The running Zigbee2MQTT transport: its topics turned into events, and its bridge requests.

Topic conventions (Zigbee2MQTT's own):
  <base>/bridge/devices         retained device list
  <base>/bridge/state           {"state": "online"|"offline"}
  <base>/bridge/info            version, coordinator, network, permit join
  <base>/bridge/event           device joined / interviewed / left
  <base>/bridge/response/<req>  answers to our bridge requests, matched by transaction
  <base>/<friendly_name>        device state (JSON object)
  <base>/<friendly_name>/availability  {"state": "online"|"offline"}
Friendly names may contain "/", so parsing works from the end of the topic.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ...remote import confirms_by_spec
from ...transports import (
    Availability,
    Core,
    DeviceList,
    DeviceSeen,
    Event,
    FirmwareAnswer,
    FirmwareStatus,
    Health,
    PairingOpened,
    ParseError,
    Report,
    Subscription,
    Transport,
    TransportError,
)
from .catalog import ieee_of, parse_bridge_devices, placeholder_id, zigbee_id
from .firmware import answer_of, status_of
from .maintenance import MaintenanceTracker
from .naming import clean_name, name_taken
from .settings import Zigbee2MQTTSettings

if TYPE_CHECKING:
    from ...registry import Device

log = logging.getLogger(__name__)

KIND = "zigbee2mqtt"
# Seconds to wait for Zigbee2MQTT to answer a bridge request. A remove waits on the device's
# leave response, which Zigbee2MQTT itself gives up on after about 10 s.
REQUEST_TIMEOUT = 30.0
# A rename is a settings write and a few publishes, with no radio traffic (ADR-0016).
RENAME_TIMEOUT = 10.0
# The retained device list carries every device's full description, and the definitions every
# device's clusters.
DEVICE_LIST_LIMIT = 8 * 1024 * 1024
PAIRING_OFF = "pairing turned off"

_PAIRING_EVENTS = ("device_joined", "device_interview", "device_leave")
_IGNORED_SUFFIXES = ("/set", "/get")
_IGNORED_BRIDGE = (
    "request/",
    "logging",
    "extensions",
    "groups",
    "definitions",
    "converters",
    "health",
)


def is_republish(stored: dict[str, Any], payload: dict[str, Any]) -> bool:
    """Zigbee2MQTT resending state Sensable already has, not news from the device.

    True when the payload carries a string `last_seen` and every key in it is already stored
    with the same JSON value (docs/specs/republished-state.md).
    """
    if not isinstance(payload.get("last_seen"), str):
        return False
    return all(k in stored and _json(stored[k]) == _json(v) for k, v in payload.items())


def _json(v: Any) -> str:
    return json.dumps(v, sort_keys=True)


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) else None


def _field(payload: dict[str, Any], key: str, sub: str) -> Any:
    """``payload[key][sub]``, or None when either is missing or ``payload[key]`` is not an
    object."""
    inner = payload.get(key)
    return inner.get(sub) if isinstance(inner, dict) else None


def _epoch_ms(v: Any) -> str | None:
    """Zigbee2MQTT's ``permit_join_end`` (epoch milliseconds) as an RFC 3339 string."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    return datetime.fromtimestamp(v / 1000, UTC).isoformat()


class Zigbee2MQTT:
    def __init__(self, plugin: Transport, settings: Zigbee2MQTTSettings, core: Core) -> None:
        self.plugin = plugin
        self.core = core
        self.base = settings.base_topic.rstrip("/")
        self.request_timeout = REQUEST_TIMEOUT
        self.rename_timeout = RENAME_TIMEOUT
        self.state: str | None = None
        self.info: dict[str, Any] = {}
        # The Sensable user whose permit_join request may be opening the window, and when it was
        # sent (docs/specs/pairing-push.md, Behavior 3).
        self._opener: tuple[str, float] | None = None
        self._pending: dict[tuple[str, str], asyncio.Future[dict[str, Any]]] = {}
        self.maintenance = MaintenanceTracker(core.bus)
        core.features.listeners.append(self.on_features)

    def close(self) -> None:
        self.maintenance.close()

    # ---------------------------------------------------------------- messages
    def subscriptions(self) -> list[Subscription]:
        return [Subscription(f"{self.base}/#", 1)]

    def size_limits(self) -> list[tuple[str, int]]:
        return [
            (f"{self.base}/bridge/devices", DEVICE_LIST_LIMIT),
            # Ignored, but past 64 KiB on a real install (244 KB on 2.14.3 with 12 devices).
            (f"{self.base}/bridge/definitions", DEVICE_LIST_LIMIT),
        ]

    def parse(self, topic: str, payload: bytes, now: datetime, retained: bool) -> list[Event]:
        if not topic.startswith(self.base + "/"):
            return []
        rest = topic[len(self.base) + 1 :]
        if rest.startswith("bridge/"):
            return self._bridge(rest[len("bridge/") :], payload)
        if rest.endswith(_IGNORED_SUFFIXES) or "/set/" in rest:
            return []
        try:
            data = json.loads(payload) if payload else None
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ParseError("not JSON") from exc
        if rest.endswith("/availability"):
            name = rest[: -len("/availability")]
            state = data.get("state") if isinstance(data, dict) else data
            if state not in ("online", "offline"):
                return []
            return [Availability(self.topic_id(name), state, name=name)]
        if not isinstance(data, dict):
            return []
        device_id = self.topic_id(rest)
        dev = self.core.registry.by_id.get(device_id)
        republish = is_republish(dev.state if dev else {}, data)
        return [Report(device_id, data, republish=republish, name=rest)]

    def topic_id(self, name: str) -> str:
        """The ID of this transport's device with the friendly name, a listed one before one that
        left the list; a provisional ID when it has none."""
        reg = self.core.registry
        dev = reg.by_name.get(name)
        if dev is not None and dev.transport == KIND:
            return dev.id
        mine = [d for d in reg.by_id.values() if d.transport == KIND and d.friendly_name == name]
        if mine:
            return max(mine, key=lambda d: d.in_catalog).id
        return placeholder_id(name)

    def _bridge(self, sub: str, raw: bytes) -> list[Event]:
        if sub.startswith(_IGNORED_BRIDGE):
            return []
        try:
            payload = json.loads(raw) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            # Very old Z2M published bridge/state as plain "online"/"offline".
            payload = {"state": raw.decode(errors="replace")}
        if sub.startswith("response/"):
            self._response(sub[len("response/") :], payload)
        elif sub == "event":
            self._event(payload)
        elif sub == "devices" and isinstance(payload, list):
            return self._devices(payload)
        elif sub == "state" and isinstance(payload, dict):
            state = payload.get("state")
            self.state = state if state in ("online", "offline") else None
            return [Health()]
        elif sub == "info" and isinstance(payload, dict):
            channel = _field(payload, "network", "channel")
            permit = payload.get("permit_join")
            was_open = self.info.get("permit_join") is True
            self.info = {
                "version": _str(payload.get("version")),
                "coordinator": _str(_field(payload, "coordinator", "type")),
                "channel": channel
                if isinstance(channel, int) and not isinstance(channel, bool)
                else None,
                "permit_join": permit if isinstance(permit, bool) else None,
                "permit_join_end": _epoch_ms(payload.get("permit_join_end")),
            }
            if permit is True and not was_open:
                return [Health(), PairingOpened(self._take_opener())]
            return [Health()]
        return []

    def _take_opener(self) -> str | None:
        """The recorded opener while it is recent enough to explain an opening; used once."""
        opener, self._opener = self._opener, None
        if opener is None or time.monotonic() - opener[1] > self.request_timeout + 5:
            return None
        return opener[0]

    def _devices(self, payload: list[Any]) -> list[Event]:
        events: list[Event] = []
        ids = set()
        for info in parse_bridge_devices(payload):
            if info.type == "Coordinator":
                continue
            placeholder = placeholder_id(info.friendly_name)
            replaces = placeholder if placeholder in self.core.registry.by_id else None
            events.append(DeviceSeen(info, replaces))
            ids.add(info.id)
        events.append(DeviceList(frozenset(ids)))
        return events

    def _response(self, path: str, payload: Any) -> None:
        txn = payload.get("transaction") if isinstance(payload, dict) else None
        fut = self._pending.get((path, txn)) if isinstance(txn, str) else None
        if fut is not None and not fut.done():
            fut.set_result(payload)

    def _event(self, payload: Any) -> None:
        """Relay join progress to the UI. Every field is device-supplied; only strings pass."""
        if not isinstance(payload, dict) or payload.get("type") not in _PAIRING_EVENTS:
            return
        data = payload.get("data")
        if not isinstance(data, dict):
            return
        out: dict[str, Any] = {"type": payload["type"]}
        if isinstance(data.get("ieee_address"), str):
            out["device"] = zigbee_id(data["ieee_address"])
        for key in ("friendly_name", "status"):
            if isinstance(data.get(key), str):
                out[key] = data[key]
        if isinstance(data.get("supported"), bool):
            out["supported"] = data["supported"]
        definition = data.get("definition")
        if isinstance(definition, dict):
            for key in ("model", "vendor", "description"):
                if isinstance(definition.get(key), str):
                    out[key] = definition[key]
        if "device" in out:
            self.core.bus.publish("pairing", out)

    def health(self) -> dict[str, Any]:
        facts = [
            {"label": label, "value": self.info.get(key)}
            for label, key in (
                ("Version", "version"),
                ("Coordinator", "coordinator"),
                ("Channel", "channel"),
            )
            if self.info.get(key) is not None
        ]
        details = {
            "permit_join": self.info.get("permit_join"),
            "permit_join_end": self.info.get("permit_join_end"),
        }
        return {"upstream": self.state, "facts": facts, "details": details}

    # ---------------------------------------------------------------- writes
    async def write(self, device: Device, key: str, value: Any) -> None:
        await self.core.publish(f"{self.base}/{device.friendly_name}/set", {key: value})

    def confirms(self, device: Device, key: str, value: Any, report: dict[str, Any]) -> bool:
        return confirms_by_spec(device, key, value, report)

    def delayed(self, device: Device) -> bool:
        return False

    # ---------------------------------------------------------------- bridge requests
    async def bridge_send(
        self, path: str, payload: dict[str, Any]
    ) -> asyncio.Future[dict[str, Any]]:
        """Publish ``<base>/bridge/request/<path>`` and return the future of its response.

        The response is the message on ``<base>/bridge/response/<path>`` carrying this request's
        ``transaction``, matched from before the publish, so one arriving during the publish
        resolves the future. Raises ``RuntimeError`` when MQTT is down or the publish fails. The
        future never resolves without a response: the caller bounds the wait, and cancels the
        future to stop waiting, which forgets the request.
        """
        txn = uuid.uuid4().hex
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[(path, txn)] = fut
        fut.add_done_callback(self._forget)
        try:
            await self.core.publish(
                f"{self.base}/bridge/request/{path}", {**payload, "transaction": txn}
            )
        except BaseException:
            fut.cancel()
            self._forget(fut)
            raise
        return fut

    def firmware(self, device: Device) -> FirmwareStatus | None:
        return status_of(device.state.get("update"))

    async def check(self, device: Device) -> asyncio.Future[FirmwareAnswer]:
        return await self._ota("check", device)

    async def update(self, device: Device) -> asyncio.Future[FirmwareAnswer]:
        return await self._ota("update", device)

    async def _ota(self, action: str, device: Device) -> asyncio.Future[FirmwareAnswer]:
        """Send ``device/ota_update/<action>`` with the device's address and nothing else: no
        firmware source ever reaches Zigbee2MQTT from Sensable (ADR-0031)."""
        raw = await self.bridge_send(f"device/ota_update/{action}", {"id": ieee_of(device.id)})
        out: asyncio.Future[FirmwareAnswer] = asyncio.get_running_loop().create_future()

        def answered(f: asyncio.Future[dict[str, Any]]) -> None:
            if not out.done() and not f.cancelled():
                out.set_result(answer_of(f.result()))

        def given_up(f: asyncio.Future[FirmwareAnswer]) -> None:
            if f.cancelled():
                raw.cancel()

        raw.add_done_callback(answered)
        out.add_done_callback(given_up)
        return out

    async def bridge_request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """``bridge_send``, then wait for the response.

        It waits until cancelled, so callers bound it with ``asyncio.timeout``
        (``request_timeout``, ``rename_timeout``).
        """
        fut = await self.bridge_send(path, payload)
        try:
            return await fut
        finally:
            fut.cancel()
            self._forget(fut)

    def _forget(self, fut: asyncio.Future[dict[str, Any]]) -> None:
        for key in [k for k, v in self._pending.items() if v is fut]:
            del self._pending[key]

    async def call(
        self,
        actor: str,
        action: str,
        target: str | None,
        request: str,
        payload: dict[str, Any],
        detail: dict[str, Any],
    ) -> None:
        """Send a bridge request and audit its outcome; ``TransportError`` unless it succeeded.

        Waits ``request_timeout`` seconds for the answer. A ``permit_join`` request records its
        actor as the window's opener, or clears the record when it closes the window or fails.
        """
        joining = request == "permit_join"
        if joining:
            self._opener = (actor, time.monotonic()) if payload.get("time", 0) > 0 else None
        try:
            async with asyncio.timeout(self.request_timeout):
                resp = await self.bridge_request(request, payload)
        except RuntimeError as exc:
            if joining:
                self._opener = None
            raise TransportError(503, str(exc)) from exc
        except TimeoutError as exc:
            if joining:
                self._opener = None
            await self.core.audit(actor, action, target, {**detail, "result": "timeout"})
            raise TransportError(504, "Zigbee2MQTT did not answer in time") from exc
        ok = resp.get("status") == "ok"
        if joining and not ok:
            self._opener = None
        await self.core.audit(actor, action, target, {**detail, "result": "ok" if ok else "error"})
        if not ok:
            raise TransportError(502, f"Zigbee2MQTT: {resp.get('error') or 'request failed'}")

    # ---------------------------------------------------------------- rename and remove
    async def rename(self, device: Device, name: str, actor: str) -> str:
        if not device.in_catalog:
            raise TransportError(409, "device is not in Zigbee2MQTT's device list")
        try:
            name = clean_name(name)
        except ValueError as exc:
            raise TransportError(422, str(exc)) from exc
        if name == device.friendly_name:
            raise TransportError(422, "name is the device's current name")
        if name_taken(self.core.registry, device, name):
            raise TransportError(409, f"another device already uses {name!r}")
        old = device.friendly_name

        async def audit(result: str) -> None:
            await self.core.audit(
                actor, "device.rename", device.id, {"from": old, "to": name, "result": result}
            )

        try:
            async with asyncio.timeout(self.rename_timeout):
                resp = await self.bridge_request(
                    "device/rename", {"from": ieee_of(device.id), "to": name}
                )
        except RuntimeError as exc:
            raise TransportError(503, str(exc)) from exc
        except TimeoutError as exc:
            await audit("timeout")
            raise TransportError(
                504,
                f"Zigbee2MQTT did not answer within {self.rename_timeout:g} s; the rename may "
                "still have been applied. After an upgrade, run `./sensable build` then "
                "`./sensable up` so the broker allows the request.",
            ) from exc
        if resp.get("status") != "ok":
            await audit("error")
            raise TransportError(409, f"Zigbee2MQTT refused the rename: {resp.get('error')}")
        await audit("ok")
        return name

    async def remove(self, device: Device, force: bool, actor: str) -> None:
        await self.call(
            actor,
            "device.remove",
            device.id,
            "device/remove",
            {"id": ieee_of(device.id), "force": force},
            {"force": force},
        )

    # ---------------------------------------------------------------- pairing
    async def on_features(self, values: dict[str, bool], changed: dict[str, bool]) -> None:
        """Close the join window when an update turns pairing off
        (docs/specs/pairing-off-closes-window.md)."""
        # Listeners run outside the features lock: a later update may have turned it back on.
        if changed.get("pairing") is not False or self.core.features.pairing:
            return
        if self.state == "offline":
            return
        self._opener = None
        try:
            async with asyncio.timeout(self.request_timeout):
                resp = await self.bridge_request("permit_join", {"time": 0})
            result = "ok" if resp.get("status") == "ok" else "error"
        except RuntimeError:
            result = "unreachable"
        except TimeoutError:
            result = "timeout"
        detail = {"time": 0, "reason": PAIRING_OFF, "result": result}
        await self.core.audit("sensable", "bridge.permit_join", None, detail)
        if result != "ok":
            log.warning("could not close the permit-join window", extra={"result": result})
