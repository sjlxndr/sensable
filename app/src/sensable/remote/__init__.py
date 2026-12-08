# SPDX-License-Identifier: Apache-2.0
"""Settings on remote devices, changed through the device's transport (ADR-0026).

Spec: docs/specs/remote-settings.md. A change is a stored request, tracked until a report from
the device carries the value, resent when the device next reports, and ended after a limit.
Which properties are settings is the core's decision, from the device's property specs
(docs/specs/transports.md, The transport contract); the transport only writes and confirms.
"""

from __future__ import annotations

import asyncio
import logging
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from ..properties import REPORTED, SETTABLE, PropertySpec
from ..storage.repo import utcnow
from ..transports import Capability, Running, TransportError

if TYPE_CHECKING:
    from ..bus import Bus
    from ..connections import Transports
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


TYPES: dict[str, SettingType] = {"numeric": "number", "binary": "boolean", "enum": "choice"}


def setting_type(spec: PropertySpec) -> SettingType | None:
    """The setting a property is: reported and settable config that is numeric, binary with both
    values, or enum (ADR-0026). None when it is not a setting."""
    if spec.category != "config" or spec.derived:
        return None
    if not (spec.access & REPORTED and spec.access & SETTABLE):
        return None
    if spec.type == "binary" and (spec.value_on is None or spec.value_off is None):
        return None
    return TYPES.get(spec.type)


def _value(spec: PropertySpec, kind: SettingType, raw: Any) -> Any:
    if kind == "boolean":
        if raw == spec.value_on:
            return True
        if raw == spec.value_off:
            return False
        return None
    return raw


def settings_of(device: Device) -> list[Setting]:
    out = []
    for spec in device.properties.values():
        kind = setting_type(spec)
        if kind is None:
            continue
        out.append(
            Setting(
                key=spec.property,
                label=spec.label or spec.name,
                type=kind,
                min=spec.value_min if kind == "number" else None,
                max=spec.value_max if kind == "number" else None,
                step=spec.value_step if kind == "number" else None,
                unit=spec.unit if kind == "number" else None,
                choices=list(spec.values or []) if kind == "choice" else None,
                description=spec.description,
                value=_value(spec, kind, device.state.get(spec.property)),
            )
        )
    return out


def raw_value(device: Device, key: str, value: Any) -> Any:
    """A setting's value as the device takes it: a boolean becomes the binary's on or off."""
    spec = device.properties[key]
    if spec.type == "binary":
        return spec.value_on if value else spec.value_off
    return value


def confirms_by_spec(device: Device, key: str, value: Any, report: dict[str, Any]) -> bool:
    """Whether ``report`` carries the setting's ``value`` (ADR-0026's rule)."""
    if key not in report:
        return False
    spec = device.properties.get(key)
    if spec is None:
        return False
    got = report[key]
    if spec.type == "binary":
        return bool(got == (spec.value_on if value else spec.value_off))
    if spec.type == "numeric":
        if isinstance(got, bool) or not isinstance(got, int | float):
            return False
        if spec.value_step:
            return abs(got - value) < spec.value_step / 2
        return abs(got - value) <= TOLERANCE * max(1.0, abs(value))
    return bool(got == value)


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
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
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
        transports: Transports,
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
        # Whether device control is on; set to the features' value when services are built.
        self.enabled: Callable[[], bool] = lambda: True
        self._latest: dict[tuple[str, str], Request] = {}
        # One writer per row at a time, so the last write is the latest state of the request.
        self._rows: dict[tuple[str, str], asyncio.Lock] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------ reads
    def transport(self, dev: Device) -> Running | None:
        """The transport that writes the device's settings: its own, while enabled, with the
        settings capability, and listing the device."""
        conn = self.transports.owner(dev)
        if conn is None or Capability.settings not in conn.plugin.capabilities:
            return None
        return conn.running if dev.in_catalog else None

    def settings(self, dev: Device) -> list[Setting]:
        return settings_of(dev) if self.transport(dev) else []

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
            if req.status == "pending" and req.sends == 0:
                # Stored, then never sent: the process stopped between the two.
                self._end(req, "failed")
                await self._save(req)
        if not control:
            await self.cancel_all()

    async def idle(self) -> None:
        """Wait for every resend under way."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()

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
        try:
            self.transports.require(dev, Capability.settings)
        except TransportError as exc:
            raise RemoteError(exc.status, exc.detail) from exc
        t = self.transport(dev)
        if t is None:
            raise RemoteError(404, "device not found")
        setting = next((s for s in settings_of(dev) if s.key == key), None)
        if setting is None:
            raise RemoteError(404, f"{key!r} is not a setting of this device")
        try:
            validate(setting, value)
        except InvalidValue as exc:
            raise RemoteError(422, str(exc)) from exc
        if not self.enabled():
            raise RemoteError(403, "device control is disabled (features.control)")
        k = (dev.id, key)
        old = self._latest.get(k)
        req = Request(
            id=str(uuid.uuid4()), device=dev.id, key=key, value=value, made_at=self.clock()
        )
        audit = (actor, "remote_setting.set", dev.id, {"key": key, "value": value})
        # The latest before the store, and stored before the send, so a report handled
        # meanwhile finds this request and no write for the old one replaces its row.
        self._latest[k] = req
        try:
            async with self._row(k):
                await self.storage.save_remote_request(req.row(), audit)
        except BaseException:
            if self._latest.get(k) is req:
                if old is None:
                    del self._latest[k]
                else:
                    self._latest[k] = old
            raise
        if old is not None and old.status == "pending":
            self._end(old, "replaced")
        self._announce(req)
        async with req.lock:
            if req.status != "pending":
                # Replaced or cancelled while it was being stored: not sent.
                return req
            try:
                await t.write(dev, key, raw_value(dev, key, value))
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
        due = []
        for req in self._pending(dev.id):
            if t.confirms(dev, req.key, req.value, report):
                self._end(req, "applied")
                await self._save(req)
            elif not republish and self._due(req):
                due.append(req)
        self._resend_later(t, dev, due)

    async def on_online(self, dev: Device) -> None:
        """``dev`` came online from another state: it is awake, so resend."""
        t = self.transport(dev)
        if t is None:
            return
        self._resend_later(t, dev, [r for r in self._pending(dev.id) if self._due(r)])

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

    async def fail(self, request: str) -> None:
        """The transport failed request ``request``: it ends failed, if still pending."""
        req = next((r for r in self._latest.values() if r.id == request), None)
        if req is not None and req.status == "pending":
            self._end(req, "failed")
            await self._save(req)

    async def cancel_all(self) -> None:
        """Device control turned off: every pending request ends cancelled."""
        for req in [r for r in self._latest.values() if r.status == "pending"]:
            self._end(req, "cancelled")
            await self._save(req)

    async def on_features(self, values: dict[str, bool], changed: dict[str, bool]) -> None:
        if not values["control"]:
            await self.cancel_all()

    # ------------------------------------------------------------------ internals
    def _pending(self, device: str) -> list[Request]:
        return [r for r in self._latest.values() if r.device == device and r.status == "pending"]

    def _due(self, req: Request) -> bool:
        """Sent before, not being sent now, under the cap, and its last send old enough."""
        if req.lock.locked() or req.sends == 0 or req.last_sent is None:
            return False
        if req.sends >= self.max_sends or not self.enabled():
            return False
        return self.clock() - req.last_sent >= timedelta(seconds=self.resend_after)

    def _resend_later(self, t: Running, dev: Device, due: list[Request]) -> None:
        """Resend in the background, so a slow publish does not hold up ingest."""
        if not due:
            return
        task = asyncio.create_task(self._resend_all(t, dev, due), name=f"remote {dev.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _resend_all(self, t: Running, dev: Device, due: list[Request]) -> None:
        for req in due:
            try:
                await self._resend(t, dev, req)
            except Exception:
                log.exception("resend of %s to %s failed", req.key, req.device)

    async def _resend(self, t: Running, dev: Device, req: Request) -> None:
        if req.lock.locked() or req.status != "pending":
            return
        if not any(s.key == req.key for s in settings_of(dev)):
            # The device no longer lists it, after a re-interview or a firmware change.
            self._end(req, "cancelled")
            await self._save(req)
            return
        async with req.lock:
            try:
                await t.write(dev, req.key, raw_value(dev, req.key, req.value))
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

    def _row(self, k: tuple[str, str]) -> asyncio.Lock:
        return self._rows.setdefault(k, asyncio.Lock())

    async def _save(self, req: Request) -> None:
        """Write the request's row, unless a newer request for the setting has replaced it."""
        k = (req.device, req.key)
        async with self._row(k):
            if self._latest.get(k) is req:
                await self.storage.save_remote_request(req.row())

    def _announce(self, req: Request) -> None:
        self.bus.publish("remote-setting", req.out())
