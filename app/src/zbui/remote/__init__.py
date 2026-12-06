# SPDX-License-Identifier: Apache-2.0
"""Settings on remote devices, changed through a transport (ADR-0026).

Spec: docs/specs/remote-settings.md. A change is a stored request, tracked until a report from
the device carries the value, resent when the device next reports, and ended after a limit.
"""

from __future__ import annotations

import asyncio
import logging
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from ..storage.repo import utcnow

if TYPE_CHECKING:
    from ..bus import Bus
    from ..registry import Device, Registry
    from ..storage.repo import Storage

log = logging.getLogger(__name__)

SettingType = Literal["number", "boolean", "choice"]
Status = Literal["pending", "applied", "not_confirmed", "replaced", "cancelled", "failed"]
SWEEP_EVERY = 60.0
# How close a number must be to a step of its grid, in steps, and to the value when it has none.
TOLERANCE = 1e-6


@dataclass
class Setting:
    """One setting a transport can write on a device, in the transport-neutral shape."""

    key: str
    label: str
    type: SettingType
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str | None = None
    choices: list[Any] | None = None
    description: str | None = None
    value: Any = None

    def out(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "min": self.min,
            "max": self.max,
            "step": self.step,
            "unit": self.unit,
            "choices": self.choices,
            "description": self.description,
            "value": self.value,
        }


class Transport(Protocol):
    """What a radio provides for device control to change its devices' settings."""

    def handles(self, device: Device) -> bool: ...

    def settings(self, device: Device) -> list[Setting]: ...

    async def write(self, device: Device, key: str, value: Any) -> None:
        """Send ``value``; raises ``RuntimeError`` when it cannot be sent now."""
        ...

    def confirms(self, device: Device, key: str, value: Any, report: dict[str, Any]) -> bool: ...


class InvalidValue(ValueError):
    """A value the setting's description refuses."""


def validate(setting: Setting, value: Any) -> None:
    """Raise ``InvalidValue`` unless ``value`` is one the setting takes (Behavior 3)."""
    if setting.type == "boolean":
        if not isinstance(value, bool):
            raise InvalidValue("value must be true or false")
    elif setting.type == "choice":
        if value not in (setting.choices or []) or isinstance(value, bool):
            raise InvalidValue(f"value must be one of {setting.choices}")
    else:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise InvalidValue("value must be a number")
        if not math.isfinite(value):
            raise InvalidValue("value must be a finite number")
        if (setting.min is not None and value < setting.min) or (
            setting.max is not None and value > setting.max
        ):
            raise InvalidValue(f"value out of range [{setting.min}, {setting.max}]")
        if setting.step:
            steps = (value - (setting.min or 0)) / setting.step
            if abs(steps - round(steps)) > TOLERANCE:
                raise InvalidValue(f"value must be a multiple of {setting.step} from the minimum")


@dataclass(eq=False)
class Request:
    id: str
    device: str
    key: str
    value: Any
    made_at: datetime
    status: Status = "pending"
    sends: int = 0
    last_sent: datetime | None = None
    ended_at: datetime | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def out(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "device": self.device,
            "key": self.key,
            "value": self.value,
            "status": self.status,
            "made_at": self.made_at.isoformat(),
            "sends": self.sends,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
        }

    def row(self) -> dict[str, Any]:
        return {
            "device_id": self.device,
            "key": self.key,
            "id": self.id,
            "value": self.value,
            "status": self.status,
            "made_at": self.made_at,
            "sends": self.sends,
            "last_sent": self.last_sent,
            "ended_at": self.ended_at,
        }

    @classmethod
    def from_row(cls, r: dict[str, Any]) -> Request:
        return cls(
            id=r["id"],
            device=r["device_id"],
            key=r["key"],
            value=r["value"],
            made_at=r["made_at"],
            status=r["status"],
            sends=r["sends"],
            last_sent=r["last_sent"],
            ended_at=r["ended_at"],
        )


class RemoteError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class RemoteSettings:
    """Holds each device's latest request per setting; sends, resends and ends them."""

    def __init__(
        self,
        storage: Storage,
        registry: Registry,
        bus: Bus,
        transports: list[Transport],
        resend_after: float,
        max_sends: int,
        limit: float,
    ) -> None:
        self.storage = storage
        self.registry = registry
        self.bus = bus
        self.transports = transports
        self.resend_after = resend_after
        self.max_sends = max_sends
        self.limit = limit
        self.clock: Callable[[], datetime] = utcnow
        self._latest: dict[tuple[str, str], Request] = {}

    # ------------------------------------------------------------------ reads
    def transport(self, dev: Device) -> Transport | None:
        return next((t for t in self.transports if t.handles(dev)), None)

    def settings(self, dev: Device) -> list[Setting]:
        t = self.transport(dev)
        return t.settings(dev) if t else []

    def get(self, device: str, key: str) -> Request | None:
        return self._latest.get((device, key))

    def is_setting(self, dev: Device, key: str) -> bool:
        return any(s.key == key for s in self.settings(dev))

    # ------------------------------------------------------------------ lifecycle
    async def start(self, control: bool) -> None:
        """Load the stored requests; with device control off, cancel the pending ones."""
        for r in await self.storage.load_remote_settings():
            req = Request.from_row(r)
            self._latest[(req.device, req.key)] = req
        if not control:
            await self.cancel_all()

    async def run(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_EVERY)
            try:
                await self.sweep()
            except Exception:
                log.exception("remote settings sweep failed")

    # ------------------------------------------------------------------ changes
    async def request(self, dev: Device, key: str, value: Any, actor: str) -> Request:
        """Store, audit and send a change. ``RemoteError`` for a refusal or a failed send."""
        t = self.transport(dev)
        if t is None:
            raise RemoteError(404, "device not found")
        setting = next((s for s in t.settings(dev) if s.key == key), None)
        if setting is None:
            raise RemoteError(404, f"{key!r} is not a setting of this device")
        try:
            validate(setting, value)
        except InvalidValue as exc:
            raise RemoteError(422, str(exc)) from exc
        old = self._latest.get((dev.id, key))
        req = Request(
            id=str(uuid.uuid4()), device=dev.id, key=key, value=value, made_at=self.clock()
        )
        audit = (actor, "remote_setting.set", dev.id, {"key": key, "value": value})
        # Stored before the send, so a report handled meanwhile finds it.
        await self.storage.save_remote_request(req.row(), audit)
        self._latest[(dev.id, key)] = req
        if old is not None and old.status == "pending":
            self._end(old, "replaced")
        self._announce(req)
        async with req.lock:
            try:
                await t.write(dev, key, value)
            except RuntimeError as exc:
                if req.status == "pending":
                    self._end(req, "failed")
                    await self._save(req)
                raise RemoteError(503, str(exc)) from exc
            req.sends += 1
            req.last_sent = self.clock()
            await self._save(req)
            self._announce(req)
        return req

    async def on_state(self, dev: Device, report: dict[str, Any], republish: bool) -> None:
        """A state message from ``dev``: confirm what it carries; resend the rest if it is news."""
        t = self.transport(dev)
        if t is None:
            return
        for req in self._pending(dev.id):
            if t.confirms(dev, req.key, req.value, report):
                self._end(req, "applied")
                await self._save(req)
            elif not republish:
                await self._resend(t, dev, req)

    async def on_online(self, dev: Device) -> None:
        """``dev`` came online from another state: it is awake, so resend."""
        t = self.transport(dev)
        if t is None:
            return
        for req in self._pending(dev.id):
            await self._resend(t, dev, req)

    async def sweep(self) -> None:
        """End requests past the limit, and those whose device no transport handles."""
        now = self.clock()
        for req in [r for r in self._latest.values() if r.status == "pending"]:
            dev = self.registry.get(req.device)
            if now - req.made_at > timedelta(seconds=self.limit):
                self._end(req, "not_confirmed")
                await self._save(req)
            elif dev is None or self.transport(dev) is None:
                self._end(req, "cancelled")
                await self._save(req)

    async def cancel_all(self) -> None:
        """Device control turned off: every pending request ends cancelled."""
        for req in [r for r in self._latest.values() if r.status == "pending"]:
            self._end(req, "cancelled")
            await self._save(req)

    async def on_features(self, values: dict[str, bool]) -> None:
        if not values["control"]:
            await self.cancel_all()

    # ------------------------------------------------------------------ internals
    def _pending(self, device: str) -> list[Request]:
        return [r for r in self._latest.values() if r.device == device and r.status == "pending"]

    async def _resend(self, t: Transport, dev: Device, req: Request) -> None:
        if req.lock.locked() or req.sends == 0 or req.last_sent is None:
            return
        if req.sends >= self.max_sends:
            return
        if self.clock() - req.last_sent < timedelta(seconds=self.resend_after):
            return
        async with req.lock:
            try:
                await t.write(dev, req.key, req.value)
            except RuntimeError as exc:
                log.warning("resend of %s to %s failed: %s", req.key, req.device, exc)
                return
            if req.status != "pending":
                return
            req.sends += 1
            req.last_sent = self.clock()
            await self._save(req)
            self._announce(req)

    def _end(self, req: Request, status: Status) -> None:
        req.status = status
        req.ended_at = self.clock()
        self._announce(req)

    async def _save(self, req: Request) -> None:
        """Write the request's row, unless a newer request for the setting has replaced it."""
        if self._latest.get((req.device, req.key)) is req:
            await self.storage.save_remote_request(req.row())

    def _announce(self, req: Request) -> None:
        self.bus.publish("remote-setting", req.out())
