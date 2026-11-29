# SPDX-License-Identifier: Apache-2.0
"""MQTT ingest: Zigbee2MQTT topics → registry, storage, alerts and live bus.

Topic conventions (unchanged from Zigbee2MQTT):
  <base>/bridge/devices         retained device catalog
  <base>/bridge/state           {"state": "online"|"offline"}
  <base>/bridge/info            version, coordinator, network
  <base>/<friendly_name>        device state (JSON object)
  <base>/<friendly_name>/availability  {"state": "online"|"offline"}
Friendly names may contain "/", so parsing works from the end of the topic.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Any

import aiomqtt
from prometheus_client import Counter

from .catalog import parse_bridge_devices
from .storage.repo import utcnow

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .config import Settings
    from .registry import Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

MQTT_MESSAGES = Counter("zbui_mqtt_messages_total", "MQTT messages received", ["kind"])

_IGNORED_SUFFIXES = ("/set", "/get")
_IGNORED_BRIDGE = (
    "request/",
    "logging",
    "event",
    "extensions",
    "groups",
    "definitions",
    "converters",
    "health",
)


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
        self.bridge_timeout = 10.0
        self._pending: dict[tuple[str, str], asyncio.Future[dict[str, Any]]] = {}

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
        if sub.startswith("response/"):
            self._response(sub[len("response/") :], raw)
            return
        if sub.startswith(_IGNORED_BRIDGE):
            return
        try:
            payload = json.loads(raw) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            # Very old Z2M published bridge/state as plain "online"/"offline".
            payload = {"state": raw.decode(errors="replace")}
        if sub == "devices" and isinstance(payload, list):
            MQTT_MESSAGES.labels("catalog").inc()
            async with self.registry.lock:
                rows = self.registry.apply_catalog(parse_bridge_devices(payload))
                await self.storage.sync_catalog(rows)
            log.info("device catalog updated", extra={"devices": len(rows)})
            self.bus.publish("catalog", {"count": len(rows)})
        elif sub == "state":
            self.registry.bridge["state"] = (payload or {}).get("state")
            self.bus.publish("bridge", {"state": self.registry.bridge["state"]})
        elif sub == "info" and isinstance(payload, dict):
            self.registry.bridge["info"] = {
                "version": payload.get("version"),
                "coordinator": (payload.get("coordinator") or {}).get("type"),
                "channel": (payload.get("network") or {}).get("channel"),
                "permit_join": payload.get("permit_join"),
            }

    def _response(self, path: str, raw: bytes) -> None:
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        txn = payload.get("transaction") if isinstance(payload, dict) else None
        fut = self._pending.get((path, txn)) if isinstance(txn, str) else None
        if fut is not None and not fut.done():
            fut.set_result(payload)

    async def _availability(self, name: str, payload: Any, now: datetime) -> None:
        MQTT_MESSAGES.labels("availability").inc()
        state = payload.get("state") if isinstance(payload, dict) else payload
        if state not in ("online", "offline"):
            return
        async with self.registry.lock:
            dev = self.registry.resolve_topic_name(name)
            dev.availability, dev.availability_at = state, now
        await self.storage.set_availability(dev.id, state, now)
        self.bus.publish("availability", {"device": dev.id, "state": state, "ts": now.isoformat()})
        await self.alerts.on_availability(dev, state, now)

    async def _state(self, name: str, payload: dict[str, Any], now: datetime) -> None:
        MQTT_MESSAGES.labels("state").inc()
        async with self.registry.lock:
            dev = self.registry.resolve_topic_name(name)
            values: list[tuple[str, float]] = []
            for key, val in payload.items():
                spec = dev.spec(key, val)
                if spec is None:
                    continue
                v = spec.to_value(val)
                if v is not None:
                    values.append((key, v))
            dev.state = {**dev.state, **payload}
            dev.last_seen = now
        await self.storage.record_state(dev.id, dev.friendly_name, now, payload, values, dev.state)
        self.bus.publish("state", {"device": dev.id, "ts": now.isoformat(), "state": payload})
        await self.alerts.on_values(dev, dict(values), now)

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
                    identifier=f"zbui-{self.settings.mqtt_username}",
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

    async def bridge_request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Publish ``<base>/bridge/request/<path>`` and return Zigbee2MQTT's response to it.

        The response is the message on ``<base>/bridge/response/<path>`` carrying this request's
        ``transaction``. Raises ``RuntimeError`` when nothing could be published and
        ``TimeoutError`` when no response arrives within ``bridge_timeout`` seconds.
        """
        if self.client is None:
            raise RuntimeError("MQTT not connected")
        txn = secrets.token_hex(8)
        key = (path, txn)
        self._pending[key] = asyncio.get_running_loop().create_future()
        try:
            try:
                await self.client.publish(
                    f"{self.base}/bridge/request/{path}",
                    json.dumps({**payload, "transaction": txn}),
                    qos=1,
                )
            except aiomqtt.MqttError as exc:
                raise RuntimeError(f"MQTT publish failed: {exc}") from exc
            async with asyncio.timeout(self.bridge_timeout):
                return await self._pending[key]
        finally:
            del self._pending[key]

    async def publish_set(self, friendly_name: str, payload: dict[str, Any]) -> None:
        if self.client is None:
            raise RuntimeError("MQTT not connected")
        await self.client.publish(f"{self.base}/{friendly_name}/set", json.dumps(payload), qos=1)
