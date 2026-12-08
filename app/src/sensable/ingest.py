# SPDX-License-Identifier: Apache-2.0
"""MQTT ingest: Zigbee2MQTT topics → registry, storage, alerts and live bus.

Topic conventions (unchanged from Zigbee2MQTT):
  <base>/bridge/devices         retained device catalog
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
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import aiomqtt
from prometheus_client import Counter

from .catalog import parse_bridge_devices, zigbee_id
from .commands import CommandTracker
from .derived import derive
from .storage.repo import utcnow

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .automations import Automations
    from .bus import Bus
    from .config import Settings
    from .registry import Registry
    from .remote import RemoteSettings
    from .storage.repo import Storage

log = logging.getLogger(__name__)

MQTT_MESSAGES = Counter("sensable_mqtt_messages_total", "MQTT messages received", ["kind"])

# Seconds to wait for Zigbee2MQTT to answer a bridge request. A remove waits on the device's
# leave response, which Zigbee2MQTT itself gives up on after about 10 s.
REQUEST_TIMEOUT = 30.0
# A rename is a settings write and a few publishes, with no radio traffic (ADR-0016).
RENAME_TIMEOUT = 10.0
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


class Ingest:
    def __init__(
        self,
        settings: Settings,
        registry: Registry,
        storage: Storage,
        alerts: AlertEngine,
        bus: Bus,
    ) -> None:
        self.settings = settings
        self.base = settings.mqtt_base_topic.rstrip("/")
        self.registry = registry
        self.storage = storage
        self.alerts = alerts
        self.bus = bus
        self.connected = False
        self.client: aiomqtt.Client | None = None
        self.request_timeout = REQUEST_TIMEOUT
        self.rename_timeout = RENAME_TIMEOUT
        self._pending: dict[tuple[str, str], asyncio.Future[dict[str, Any]]] = {}
        self.commands = CommandTracker(
            registry,
            bus,
            lambda name, payload: self.publish_set(name, payload),
            settings.command_resend_after,
            settings.command_max_sends,
        )
        # Set once services are built: remote settings see every report (ADR-0026).
        self.remote: RemoteSettings | None = None
        # Set once services are built: rules see every report (docs/specs/automations.md).
        self.automations: Automations | None = None

    # ------------------------------------------------------------------ dispatch
    async def handle(self, topic: str, raw: bytes, now: datetime | None = None) -> None:
        now = now or utcnow()
        if not topic.startswith(self.base + "/"):
            return
        rest = topic[len(self.base) + 1 :]
        if rest.startswith("bridge/"):
            await self._bridge(rest[len("bridge/") :], raw)
            return
        if rest.endswith(_IGNORED_SUFFIXES) or "/set/" in rest:
            return
        try:
            payload = json.loads(raw) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            MQTT_MESSAGES.labels("invalid").inc()
            log.warning("non-JSON payload ignored", extra={"topic": topic})
            return
        if rest.endswith("/availability"):
            await self._availability(rest[: -len("/availability")], payload, now)
        elif isinstance(payload, dict):
            await self._state(rest, payload, now)
        else:
            MQTT_MESSAGES.labels("ignored").inc()

    async def _bridge(self, sub: str, raw: bytes) -> None:
        if sub.startswith(_IGNORED_BRIDGE):
            return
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
            MQTT_MESSAGES.labels("catalog").inc()
            async with self.registry.lock:
                rows = self.registry.apply_catalog(parse_bridge_devices(payload))
                await self.storage.sync_catalog(rows)
            log.info("device catalog updated", extra={"devices": len(rows)})
            self.bus.publish("catalog", {"count": len(rows)})
        elif sub == "state":
            self.registry.bridge["state"] = (payload or {}).get("state")
            self._publish_bridge()
        elif sub == "info" and isinstance(payload, dict):
            self.registry.bridge["info"] = {
                "version": payload.get("version"),
                "coordinator": (payload.get("coordinator") or {}).get("type"),
                "channel": (payload.get("network") or {}).get("channel"),
                "permit_join": payload.get("permit_join"),
                "permit_join_end": _epoch_ms(payload.get("permit_join_end")),
            }
            self._publish_bridge()

    def _publish_bridge(self) -> None:
        b = self.registry.bridge
        self.bus.publish("bridge", {"state": b["state"], **(b["info"] or {})})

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
            self.bus.publish("pairing", out)

    async def _availability(self, name: str, payload: Any, now: datetime) -> None:
        MQTT_MESSAGES.labels("availability").inc()
        state = payload.get("state") if isinstance(payload, dict) else payload
        if state not in ("online", "offline"):
            return
        async with self.registry.lock:
            dev = self.registry.resolve_topic_name(name)
            was = dev.availability
            dev.availability, dev.availability_at = state, now
        await self.storage.set_availability(dev.id, state, now)
        self.bus.publish("availability", {"device": dev.id, "state": state, "ts": now.isoformat()})
        await self.alerts.on_availability(dev, state, now)
        if self.automations is not None:
            await self.automations.on_availability(dev, state, now)
        if self.remote is not None and state == "online" and was != "online":
            await self.remote.on_online(dev)

    async def _state(self, name: str, payload: dict[str, Any], now: datetime) -> None:
        async with self.registry.lock:
            dev = self.registry.resolve_topic_name(name)
            republish = is_republish(dev.state, payload)
            if self.automations is not None:
                # Before the tracker and the merge: a hand switch is judged against both.
                self.automations.before_report(dev, payload, republish, now)
            # Before the republish return: the answer to a command for the value the device
            # already has is a republish (docs/specs/command-tracking.md).
            self.commands.observe(dev, payload)
            if not republish:
                MQTT_MESSAGES.labels("state").inc()
                derived = derive(dev.properties, payload)
                # A payload key naming a derived property is not the device's to set.
                reported = {k: v for k, v in payload.items() if k not in derived}
                values: list[tuple[str, float]] = []
                for key, val in reported.items():
                    spec = dev.spec(key, val)
                    if spec is None:
                        continue
                    v = spec.to_value(val)
                    if v is not None:
                        values.append((key, v))
                values += [(k, v) for k, v in derived.items() if v is not None]
                state = {**reported, **derived}
                dev.state = {**dev.state, **state}
                dev.last_seen = now
        if self.remote is not None:
            # A republish too, for the same reason as commands.observe; it only confirms.
            await self.remote.on_state(dev, payload, republish)
        if republish:
            MQTT_MESSAGES.labels("republished").inc()
            return
        await self.storage.record_state(dev.id, dev.friendly_name, now, payload, values, dev.state)
        self.bus.publish("state", {"device": dev.id, "ts": now.isoformat(), "state": state})
        await self.alerts.on_values(dev, dict(values), now)
        if self.automations is not None:
            await self.automations.after_report(dev, dict(values), now)

    # ------------------------------------------------------------------ MQTT loop
    async def run(self) -> None:
        password = self.settings.read_secret(self.settings.mqtt_password_file)
        backoff = 1.0
        while True:
            try:
                async with aiomqtt.Client(
                    hostname=self.settings.mqtt_host,
                    port=self.settings.mqtt_port,
                    username=self.settings.mqtt_username,
                    password=password,
                    identifier=f"sensable-{self.settings.mqtt_username}",
                    keepalive=30,
                ) as client:
                    self.client = client
                    await client.subscribe(f"{self.base}/#", qos=1)
                    self.connected = True
                    backoff = 1.0
                    log.info("mqtt connected", extra={"host": self.settings.mqtt_host})
                    async for msg in client.messages:
                        try:
                            await self.handle(str(msg.topic), bytes(msg.payload or b""))
                        except Exception:
                            log.exception(
                                "failed to handle message", extra={"topic": str(msg.topic)}
                            )
            except aiomqtt.MqttError as exc:
                self.connected = False
                self.client = None
                log.warning(
                    "mqtt disconnected; retrying", extra={"error": str(exc), "retry_in": backoff}
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def publish_set(self, friendly_name: str, payload: dict[str, Any]) -> None:
        """Publish ``<base>/<friendly_name>/set``.

        Raises ``RuntimeError`` when MQTT is down or the publish fails.
        """
        if self.client is None:
            raise RuntimeError("MQTT not connected")
        try:
            await self.client.publish(
                f"{self.base}/{friendly_name}/set", json.dumps(payload), qos=1
            )
        except aiomqtt.MqttError as exc:
            raise RuntimeError(f"MQTT publish failed: {exc}") from exc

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
        if self.client is None:
            raise RuntimeError("MQTT not connected")
        txn = uuid.uuid4().hex
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[(path, txn)] = fut
        fut.add_done_callback(self._forget)
        try:
            try:
                await self.client.publish(
                    f"{self.base}/bridge/request/{path}",
                    json.dumps({**payload, "transaction": txn}),
                    qos=1,
                )
            except aiomqtt.MqttError as exc:
                raise RuntimeError(f"MQTT publish failed: {exc}") from exc
        except BaseException:
            fut.cancel()
            self._forget(fut)
            raise
        return fut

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


def _epoch_ms(v: Any) -> str | None:
    """Zigbee2MQTT's ``permit_join_end`` (epoch milliseconds) as an RFC 3339 string."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    return datetime.fromtimestamp(v / 1000, UTC).isoformat()
