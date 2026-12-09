# SPDX-License-Identifier: Apache-2.0
"""Firmware updates through the transport contract (ADR-0031).

Spec: docs/specs/firmware-updates.md. Holds each device's firmware status, computed by its
transport from the device's stored state, and the checks and updates Sensable sent, tracked in
memory until the transport answers; a restart drops the requests.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, cast

from .storage.repo import utcnow
from .transports import Capability, FirmwareAnswer, FirmwareStatus, Updates

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .connections import Transports
    from .registry import Device, Registry

log = logging.getLogger(__name__)

Action = Literal["check", "update"]
Status = Literal["pending", "ok", "error", "unknown"]
# Seconds to wait for the transport's answer. Zigbee2MQTT answers an update once it is installed,
# 10 to 100 minutes on; a battery device answers a check only once it wakes.
LIMITS: dict[str, float] = {"check": 600.0, "update": 10800.0}
KEEP_ENDED = 3600.0


@dataclass(eq=False)
class FirmwareRequest:
    id: str
    device: str
    action: Action
    created: datetime
    deadline: datetime | None
    status: Status = "pending"
    ended: datetime | None = None
    error: str | None = None
    update_available: bool | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def out(self, *, error: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "device": self.device,
            "action": self.action,
            "status": self.status,
            "created": self.created.isoformat(),
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "ended": self.ended.isoformat() if self.ended else None,
            "update_available": self.update_available,
        }
        if error:
            out["error"] = self.error
        return out


def status_out(status: FirmwareStatus | None) -> dict[str, Any] | None:
    return None if status is None else dataclasses.asdict(status)


class Firmware:
    """Each device's held status, and every request until it ends and is dropped."""

    def __init__(
        self, registry: Registry, transports: Transports, alerts: AlertEngine, bus: Bus
    ) -> None:
        self.registry = registry
        self.transports = transports
        self.alerts = alerts
        self.bus = bus
        self.limits = dict(LIMITS)
        self.keep_ended = KEEP_ENDED
        self._statuses: dict[str, FirmwareStatus] = {}
        self._requests: dict[str, FirmwareRequest] = {}
        self._reserved: set[str] = set()

    # ------------------------------------------------------------------ statuses
    def offers(self, dev: Device) -> bool:
        """Whether the device's transport is enabled and has firmware updates."""
        conn = self.transports.owner(dev)
        return conn is not None and Capability.firmware in conn.plugin.capabilities

    def status(self, dev: Device) -> FirmwareStatus | None:
        return self._statuses.get(dev.id)

    def _compute(self, dev: Device) -> FirmwareStatus | None:
        if not self.offers(dev):
            return None
        conn = self.transports.owner(dev)
        assert conn is not None
        new = cast(Updates, conn.running).firmware(dev)
        held = self._statuses.get(dev.id)
        if new is not None and new.state == "updating" and held is not None:
            # A progress report may leave out the versions: keep the last known.
            new = dataclasses.replace(
                new,
                installed=new.installed if new.installed is not None else held.installed,
                available=new.available if new.available is not None else held.available,
            )
        return new

    def _hold(self, dev: Device, status: FirmwareStatus | None) -> None:
        if status is None:
            self._statuses.pop(dev.id, None)
        else:
            self._statuses[dev.id] = status

    async def start(self) -> None:
        """Compute every device's status, then settle the alert on them."""
        for dev in list(self.registry.by_id.values()):
            self._hold(dev, self._compute(dev))
        await self.alerts.settle_firmware()

    async def on_report(self, dev: Device, now: datetime) -> None:
        """After a report that is not a republish: recompute the device's status, and announce
        and hand it to the alert engine when it changed."""
        if not self.offers(dev):
            return
        new = self._compute(dev)
        if new == self._statuses.get(dev.id):
            return
        self._hold(dev, new)
        self.bus.publish("firmware", {"device": dev.id, "firmware": status_out(new)})
        await self.alerts.on_firmware(dev, new, now)

    # ------------------------------------------------------------------ requests
    def reserve(self, device: str) -> bool:
        """Hold the device for one request; False when one is pending or being sent.

        The caller calls ``release`` on every exit, after ``record`` when the request went out.
        """
        if device in self._reserved or any(
            r.device == device and r.status == "pending" for r in self._requests.values()
        ):
            return False
        self._reserved.add(device)
        return True

    def release(self, device: str) -> None:
        self._reserved.discard(device)

    def record(
        self, device: str, action: Action, answer: asyncio.Future[FirmwareAnswer]
    ) -> FirmwareRequest:
        """Track a request whose publish has just succeeded, until ``answer`` resolves.

        Callers record with no await between the publish and this call.
        """
        now = utcnow()
        req = FirmwareRequest(
            id=str(uuid.uuid4()),
            device=device,
            action=action,
            created=now,
            deadline=now + timedelta(seconds=self.limits[action]),
        )
        self._requests[req.id] = req
        self._announce(req)
        req.task = asyncio.create_task(self._wait(req, answer), name=f"firmware {req.id}")
        return req

    def close(self) -> None:
        for req in self._requests.values():
            if req.task is not None:
                req.task.cancel()

    def list(self) -> list[FirmwareRequest]:
        """Every request held, newest first."""
        self._sweep()
        return sorted(reversed(self._requests.values()), key=lambda r: r.created, reverse=True)

    async def _wait(self, req: FirmwareRequest, answer: asyncio.Future[FirmwareAnswer]) -> None:
        try:
            async with asyncio.timeout(self.limits[req.action]):
                got = await answer
        except TimeoutError:
            self._end(req, "unknown", None)
            return
        if got.ok:
            req.update_available = got.update_available if req.action == "check" else None
            self._end(req, "ok", None)
        else:
            self._end(req, "error", got.error or "request failed")

    def _end(self, req: FirmwareRequest, status: Status, error: str | None) -> None:
        req.status = status
        req.error = error
        req.deadline = None
        req.ended = utcnow()
        req.task = None
        # Quoted: the error text comes from the transport, and a newline in it would start a
        # log line of its own.
        suffix = f": {error!r}" if error else ""
        log.info("firmware %s of %s ended %s%s", req.action, req.device, status, suffix)
        self._announce(req)

    def _announce(self, req: FirmwareRequest) -> None:
        self._sweep()
        self.bus.publish("firmware-request", req.out(error=False))

    def _sweep(self) -> None:
        cutoff = utcnow() - timedelta(seconds=self.keep_ended)
        for key, req in list(self._requests.items()):
            if req.ended is not None and req.ended < cutoff:
                del self._requests[key]
