# SPDX-License-Identifier: Apache-2.0
"""Transports: what a radio provides to Sensable (docs/specs/transports.md).

Each folder here is one transport. Its ``transport`` export describes it; ``build`` returns the
running transport, which turns the messages on its own MQTT connection into the neutral events
below and writes to its devices. The core applies the events, refusing those outside the
transport's IDs.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..discovery import discover
from ..properties import DeviceInfo

if TYPE_CHECKING:
    from fastapi import APIRouter

    from ..bus import Bus
    from ..features import Features
    from ..registry import Device, Registry
    from ..storage.repo import Storage


class Capability(StrEnum):
    complete_list = "complete_list"
    """Publishes its whole device list; a device of its own missing from it is removed."""
    pairing = "pairing"
    rename = "rename"
    remove = "remove"
    maintenance = "maintenance"
    raw_messages = "raw_messages"
    commands = "commands"
    settings = "settings"
    firmware = "firmware"
    """Reports each device's firmware status, and checks for and installs updates
    (docs/specs/firmware-updates.md)."""


class ParseError(ValueError):
    """A message the transport cannot read; the core counts and logs it."""


class TransportError(Exception):
    """A refusal from a transport's rename or remove, answered with ``status``."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class Subscription:
    filter: str
    qos: int = 1


# ---------------------------------------------------------------- events
@dataclass(frozen=True)
class DeviceSeen:
    """A device the transport lists, described; ``replaces`` names a provisional device whose
    state and history become this one's."""

    info: DeviceInfo
    replaces: str | None = None


@dataclass(frozen=True)
class DeviceList:
    """Every ID the transport knows (``complete_list`` transports only)."""

    ids: frozenset[str]


@dataclass(frozen=True)
class Report:
    """Values a device reported. ``name`` names a device the core does not know yet."""

    id: str
    payload: dict[str, Any]
    republish: bool = False
    name: str | None = None


@dataclass(frozen=True)
class Availability:
    id: str
    state: str  # online | offline
    name: str | None = None


@dataclass(frozen=True)
class Health:
    """The transport's ``health()`` changed."""


@dataclass(frozen=True)
class WriteFailed:
    """The network server failed the settings request ``request`` to device ``id``."""

    id: str
    request: str


@dataclass(frozen=True)
class PairingOpened:
    """The transport's join window went from not open to open. ``opener`` is the email of the
    Sensable user whose request opened it, None when something else did or the transport cannot
    tell (docs/specs/pairing-push.md)."""

    opener: str | None = None


Event = DeviceSeen | DeviceList | Report | Availability | Health | WriteFailed | PairingOpened


# ---------------------------------------------------------------- settings
class ConnectionSettings(Protocol):
    """What the core reads from a transport's settings to connect it."""

    @property
    def url(self) -> str: ...

    @property
    def username(self) -> str | None: ...

    @property
    def password_file(self) -> Path | None: ...

    @property
    def max_devices(self) -> int: ...


class TransportSettings(BaseSettings):
    """A base for a transport's settings model; a transport sets its own ``env_prefix``."""

    model_config = SettingsConfigDict(extra="ignore")

    url: str = "mqtt://mosquitto:1883"
    username: str | None = None
    password_file: Path | None = None
    max_devices: int = Field(default=500, ge=1)


# ---------------------------------------------------------------- the running transport
class Running(Protocol):
    def subscriptions(self) -> Sequence[Subscription]: ...

    def size_limits(self) -> Sequence[tuple[str, int]]:
        """Topic filters whose messages may pass 64 KiB, each with its limit."""
        ...

    def parse(self, topic: str, payload: bytes, now: datetime, retained: bool) -> Sequence[Event]:
        """The events a message means, in order; raises ``ParseError``. Performs no I/O.
        ``retained`` is the message's retain flag."""
        ...

    async def write(self, device: Device, key: str, value: Any) -> None:
        """Publish one command or settings change; ``RuntimeError`` when it cannot be sent."""
        ...

    def confirms(self, device: Device, key: str, value: Any, report: dict[str, Any]) -> bool: ...

    def delayed(self, device: Device) -> bool: ...

    def health(self) -> dict[str, Any]:
        """``upstream`` (online, offline or None), ``facts`` (label and value each) and
        ``details`` (read only by the transport's own web code)."""
        ...


class Renames(Protocol):
    async def rename(self, device: Device, name: str, actor: str) -> str:
        """Rename ``device`` at the radio; the name applied. ``TransportError`` to refuse."""
        ...


class Removes(Protocol):
    async def remove(self, device: Device, force: bool, actor: str) -> None: ...


@dataclass(frozen=True)
class FirmwareStatus:
    """What a device says about its firmware (docs/specs/firmware-updates.md, Behavior 1)."""

    state: Literal["current", "available", "scheduled", "updating"]
    installed: str | None
    available: str | None
    progress: float | None
    remaining: int | None
    notes: str | None
    source: str | None


@dataclass(frozen=True)
class FirmwareAnswer:
    """How the transport answered a check or an update."""

    ok: bool
    error: str | None
    update_available: bool | None = None


class Updates(Protocol):
    """A transport with ``firmware`` (docs/specs/firmware-updates.md, Behavior 2)."""

    def firmware(self, device: Device) -> FirmwareStatus | None:
        """The device's status, from ``device.state``; None when it reports none. No I/O."""
        ...

    async def check(self, device: Device) -> asyncio.Future[FirmwareAnswer]:
        """Publish a check and hand back its pending answer. ``RuntimeError`` when it cannot
        be sent."""
        ...

    async def update(self, device: Device) -> asyncio.Future[FirmwareAnswer]:
        """Publish an update and hand back its pending answer, as ``check``."""
        ...


@runtime_checkable
class Closes(Protocol):
    def close(self) -> None: ...


@dataclass
class Core:
    """What the core hands a transport's ``build``."""

    kind: str
    registry: Registry
    bus: Bus
    storage: Storage
    features: Features
    publish_fn: Callable[[str, Any, int], Any]
    connected_fn: Callable[[], bool]

    async def publish(self, topic: str, payload: Any, qos: int = 1) -> None:
        """Publish on this transport's connection. ``RuntimeError`` when the topic holds a
        wildcard or an empty segment, when not connected, or when the publish fails."""
        await self.publish_fn(topic, payload, qos)

    @property
    def connected(self) -> bool:
        return self.connected_fn()

    async def audit(
        self, actor: str, action: str, target: str | None, detail: dict[str, Any]
    ) -> None:
        await self.storage.audit(actor, action, target, detail)


# ---------------------------------------------------------------- setup
# A base topic goes into the broker's ACL lines, so nothing that would widen them: no MQTT
# wildcard, no $-topic, no empty level, no whitespace (docs/specs/hardening-items.md).
BASE_TOPIC = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
# Where the app container sees the password setup generates for the bundled broker's user
# ``sensable``, which the transports on that broker connect as.
BROKER_PASSWORD_FILE = "/run/secrets/transports/mosquitto.txt"  # noqa: S105 - a path


class SetupEnv(Protocol):
    """What a transport's setup hook reads: setup's ``.env``, limited to the hook's ``keys``."""

    root: Path
    domain: str
    simulator: bool
    """The ``dev`` profile is on."""

    def get(self, key: str, default: str | None = None) -> str: ...

    def flag(self, key: str, default: bool = False) -> bool: ...

    def error(self, message: str) -> None:
        """Fail setup and ``check`` with ``message``, which names the key."""


@dataclass(frozen=True)
class Route:
    """A Pomerium route to a transport's own web page, reachable by admins only."""

    host: str
    to: str
    websockets: bool = False


def _renders_nothing(secrets: Path) -> list[str]:
    return []


@dataclass
class SetupPart:
    """An enabled transport's part of setup (docs/specs/transports.md, Phase 2c)."""

    app_env: dict[str, str] = field(default_factory=dict)
    """Keys of its ``settings_model`` and their values, written to ``data/app.env``."""
    users: tuple[str, ...] = ()
    """Mosquitto users besides ``sensable``, each with ``secrets/mqtt_<user>.txt``."""
    acl: dict[str, list[str]] = field(default_factory=dict)
    """Mosquitto ACL lines by user."""
    routes: list[Route] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    """Names the local CA's certificate carries."""
    render: Callable[[Path], list[str]] = _renders_nothing
    """Writes the transport's own files, given the secrets directory; returns notes."""


@dataclass(frozen=True)
class Setup:
    """How ``sensable setup`` and ``check`` prepare a transport."""

    keys: frozenset[str]
    """Every ``.env`` key the transport, its Compose service or the CLI reads for it."""
    plan: Callable[[SetupEnv], SetupPart]
    profile: str | None = None
    """The Compose profile that runs the transport's container."""
    overlay: str | None = None
    """The Compose file, loaded through ``COMPOSE_FILE``, that only this transport needs."""


@dataclass(frozen=True)
class Transport:
    """The export of a transport folder."""

    kind: str
    title: str
    namespaces: tuple[str, ...]
    id_pattern: re.Pattern[str]
    capabilities: frozenset[Capability]
    settings_model: type[Any]
    build: Callable[[Transport, Any, Core], Running]
    experimental: bool = False
    provisional: Callable[[str], bool] = field(default=lambda device_id: False)
    """Whether an ID stands for a device the transport has not listed yet."""
    router: APIRouter | None = None
    """Mounted under ``/api/v1/transports/<kind>/`` while the transport is enabled."""
    setup: Setup | None = None

    def refusal(self, device_id: str) -> str | None:
        """Why ``device_id`` is not one of this transport's IDs, or None."""
        ns, sep, rest = device_id.partition(":")
        if not sep or ns not in self.namespaces:
            return "namespace"
        if not self.id_pattern.fullmatch(rest):
            return "pattern"
        return None


def installed() -> list[Transport]:
    """Every transport folder's export, ordered by folder name."""
    return discover("sensable.transports", "transport")
