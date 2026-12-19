# SPDX-License-Identifier: Apache-2.0
"""One MQTT connection per enabled transport, run by the core (docs/specs/transports.md,
Connections): its reconnect loop, its size limits, and the hand-off of each message to the
transport's ``parse`` and then to the core."""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import aiomqtt
from prometheus_client import Counter

from .storage.repo import utcnow
from .transports import (
    Capability,
    Closes,
    ConnectionSettings,
    Core,
    Event,
    ParseError,
    Running,
    Transport,
    TransportError,
)

if TYPE_CHECKING:
    from .bus import Bus
    from .features import Features
    from .registry import Device, Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

MQTT_MESSAGES = Counter(
    "sensable_mqtt_messages_total", "MQTT messages applied", ["transport", "kind"]
)
DROPPED = Counter(
    "sensable_transport_dropped_total",
    "Messages and events a transport sent that Sensable refused",
    ["transport", "reason"],
)
DEFAULT_LIMIT = 64 * 1024

Apply = Callable[["Connection", Sequence[Event], datetime], Awaitable[None]]


def check_topic(topic: str) -> None:
    """``RuntimeError`` for a topic with an empty segment or a wildcard: never published."""
    if any(not seg or "+" in seg or "#" in seg for seg in topic.split("/")):
        raise RuntimeError(f"refused to publish to {topic!r}")


def drop(kind: str, reason: str) -> None:
    DROPPED.labels(kind, reason).inc()


class Connection:
    """One transport's MQTT client and the running transport behind it."""

    def __init__(self, plugin: Transport, settings: ConnectionSettings, apply: Apply) -> None:
        self.plugin = plugin
        self.kind = plugin.kind
        self.settings = settings
        self.apply = apply
        self.running: Running = None  # type: ignore[assignment]  # set by Transports.build
        self.client: Any = None
        self.connected = False
        self.on_change: Callable[[], None] = lambda: None

    # ---------------------------------------------------------------- messages
    def subscribed(self, topic: str) -> bool:
        t = aiomqtt.Topic(topic)
        return any(t.matches(s.filter) for s in self.running.subscriptions())

    def limit(self, topic: str) -> int:
        t = aiomqtt.Topic(topic)
        return next((n for f, n in self.running.size_limits() if t.matches(f)), DEFAULT_LIMIT)

    async def handle(
        self, topic: str, raw: bytes, now: datetime | None = None, retained: bool = False
    ) -> None:
        now = now or utcnow()
        if len(raw) > self.limit(topic):
            drop(self.kind, "size")
            log.warning(
                "%s: message on %s over its size limit dropped",
                self.kind,
                topic,
                extra={"transport": self.kind, "topic": topic, "bytes": len(raw)},
            )
            return
        try:
            events = self.running.parse(topic, raw, now, retained)
        except ParseError as exc:
            drop(self.kind, "parse")
            log.warning(
                "%s: message on %s refused (parse)",
                self.kind,
                topic,
                extra={"transport": self.kind, "topic": topic, "error": str(exc)},
            )
            return
        await self.apply(self, events, now)

    async def publish(self, topic: str, payload: Any, qos: int = 1) -> None:
        check_topic(topic)
        if self.client is None:
            raise RuntimeError(f"{self.plugin.title} is not connected")
        data = payload if isinstance(payload, str | bytes) else json.dumps(payload)
        try:
            await self.client.publish(topic, data, qos=qos)
        except aiomqtt.MqttError as exc:
            raise RuntimeError(f"MQTT publish failed: {exc}") from exc

    # ---------------------------------------------------------------- the loop
    def _client(self) -> aiomqtt.Client:
        url = urlsplit(self.settings.url)
        tls = url.scheme == "mqtts"
        if url.scheme not in ("mqtt", "mqtts") or not url.hostname:
            raise ValueError(f"{self.kind}: the broker URL must be mqtt:// or mqtts:// with a host")
        password_file = self.settings.password_file
        password = password_file.read_text(encoding="utf-8").strip() if password_file else None
        return aiomqtt.Client(
            hostname=url.hostname,
            port=url.port or (8883 if tls else 1883),
            username=self.settings.username,
            password=password,
            identifier=f"sensable-{self.kind}",
            keepalive=30,
            tls_context=ssl.create_default_context() if tls else None,
        )

    def _set(self, connected: bool) -> None:
        if connected != self.connected:
            self.connected = connected
            self.on_change()

    async def run(self) -> None:
        backoff = 1.0
        host = urlsplit(self.settings.url).hostname
        while True:
            try:
                async with self._client() as client:
                    for s in self.running.subscriptions():
                        await client.subscribe(s.filter, qos=s.qos)
                    self.client = client
                    self._set(True)
                    backoff = 1.0
                    log.info("mqtt connected", extra={"transport": self.kind, "host": host})
                    async for msg in client.messages:
                        try:
                            await self.handle(
                                str(msg.topic),
                                bytes(msg.payload or b""),
                                retained=msg.retain,
                            )
                        except Exception:
                            log.exception(
                                "failed to handle message",
                                extra={"transport": self.kind, "topic": str(msg.topic)},
                            )
            except aiomqtt.MqttError as exc:
                # Mark down at once, before the backoff sleep, or readiness and transports.connected
                # would report connected with a dead client for the whole retry delay.
                self.client = None
                self._set(False)
                log.warning(
                    "mqtt disconnected; retrying",
                    extra={
                        "transport": self.kind,
                        "host": host,
                        "error": str(exc),
                        "retry_in": backoff,
                    },
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
            finally:
                # Also covers the task being cancelled when the color stands down (no except runs
                # then), so a color that is not active holds no broker identity. _set is idempotent,
                # so repeating it after the except path is harmless.
                self.client = None
                self._set(False)


def _connected(conn: Connection) -> bool:
    return conn.connected


class Transports:
    """The installed transports, and a connection for each enabled one."""

    def __init__(self, installed: Sequence[Transport], enabled: Sequence[str]) -> None:
        self.installed = {t.kind: t for t in installed}
        for name in enabled:
            if name not in self.installed:
                raise ValueError(f"SENSABLE_TRANSPORTS: {name!r} is not an installed transport")
        self.enabled = list(dict.fromkeys(enabled))
        self.connections: dict[str, Connection] = {}

    def build(
        self,
        registry: Registry,
        bus: Bus,
        storage: Storage,
        features: Features,
        apply: Apply,
    ) -> None:
        for kind in self.enabled:
            plugin = self.installed[kind]
            conn = Connection(plugin, plugin.settings_model(), apply)
            core = Core(
                kind, registry, bus, storage, features, conn.publish, partial(_connected, conn)
            )
            conn.running = plugin.build(plugin, conn.settings, core)
            conn.on_change = partial(self._announce, bus, kind)
            self.connections[kind] = conn
        if not self.enabled:
            log.warning("no transport is enabled: set SENSABLE_TRANSPORTS")

    def _announce(self, bus: Bus, kind: str) -> None:
        bus.publish("transport", self.entry(kind))

    # ---------------------------------------------------------------- lookups
    def connection(self, kind: str) -> Connection:
        return self.connections[kind]

    def running(self, kind: str) -> Any:
        return self.connections[kind].running

    def title(self, kind: str) -> str:
        plugin = self.installed.get(kind)
        return plugin.title if plugin else kind

    def provisional(self, device_id: str, kind: str) -> bool:
        plugin = self.installed.get(kind)
        return plugin is not None and plugin.provisional(device_id)

    def owner(self, dev: Device) -> Connection | None:
        """The connection of the device's transport, or None when that transport is off."""
        return self.connections.get(dev.transport)

    def require(self, dev: Device, capability: Capability) -> Connection:
        """The device's transport, or a 409 ``TransportError``: not enabled, or without
        ``capability``."""
        conn = self.owner(dev)
        if conn is None:
            raise TransportError(409, f"{self.title(dev.transport)} is not enabled")
        if capability not in conn.plugin.capabilities:
            raise TransportError(409, f"{conn.plugin.title} does not support {capability}")
        return conn

    @property
    def connected(self) -> bool:
        return all(c.connected for c in self.connections.values())

    def entry(self, kind: str) -> dict[str, Any]:
        conn = self.connections[kind]
        health = conn.running.health()
        return {
            "kind": kind,
            "title": conn.plugin.title,
            "experimental": conn.plugin.experimental,
            "capabilities": sorted(conn.plugin.capabilities),
            "connected": conn.connected,
            "upstream": health.get("upstream"),
            "facts": health.get("facts", []),
            "details": health.get("details", {}),
        }

    def entries(self) -> list[dict[str, Any]]:
        return [self.entry(k) for k in self.connections]

    # ---------------------------------------------------------------- work
    async def handle(
        self, topic: str, raw: bytes, now: datetime | None = None, retained: bool = False
    ) -> None:
        """Hand a message, with its retain flag, to the connection subscribed to its topic."""
        for conn in self.connections.values():
            if conn.subscribed(topic):
                await conn.handle(topic, raw, now, retained)
                return

    async def write(self, dev: Device, key: str, value: Any) -> None:
        """Write through the device's transport; ``RuntimeError`` when it cannot be sent."""
        conn = self.owner(dev)
        if conn is None:
            raise RuntimeError(f"{self.title(dev.transport)} is not enabled")
        await conn.running.write(dev, key, value)

    def tasks(self) -> list[asyncio.Task[None]]:
        return [
            asyncio.create_task(c.run(), name=f"transport {k}") for k, c in self.connections.items()
        ]

    def close(self) -> None:
        for c in self.connections.values():
            if isinstance(c.running, Closes):
                c.running.close()
