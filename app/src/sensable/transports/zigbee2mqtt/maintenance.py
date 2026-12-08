# SPDX-License-Identifier: Apache-2.0
"""Re-interviews and reconfigures tracked until Zigbee2MQTT answers (ADR-0023, phase 2).

Spec: docs/specs/maintenance-tracking.md. Requests live in memory only; a restart drops them.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from ...storage.repo import utcnow

if TYPE_CHECKING:
    from ...bus import Bus

log = logging.getLogger(__name__)

Action = Literal["interview", "configure"]
Status = Literal["pending", "ok", "error", "unknown"]
# Seconds to wait for Zigbee2MQTT's answer. A battery device answers only once it wakes.
LIMIT = 600.0
KEEP_ENDED = 300.0


@dataclass(eq=False)
class MaintenanceRequest:
    id: str
    device: str
    action: Action
    created: datetime
    deadline: datetime | None
    status: Status = "pending"
    ended: datetime | None = None
    error: str | None = None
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
        }
        if error:
            out["error"] = self.error
        return out


class MaintenanceTracker:
    """Holds every request, waits for each answer and ends it."""

    def __init__(self, bus: Bus) -> None:
        self.bus = bus
        self.limit = LIMIT
        self.keep_ended = KEEP_ENDED
        self._requests: dict[str, MaintenanceRequest] = {}
        self._reserved: set[str] = set()

    # ------------------------------------------------------------------ changes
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
        self, device: str, action: Action, answer: asyncio.Future[dict[str, Any]]
    ) -> MaintenanceRequest:
        """Track a request whose publish has just succeeded, until ``answer`` resolves.

        Callers record with no await between the publish and this call.
        """
        now = utcnow()
        req = MaintenanceRequest(
            id=str(uuid.uuid4()),
            device=device,
            action=action,
            created=now,
            deadline=now + timedelta(seconds=self.limit),
        )
        self._requests[req.id] = req
        self._announce(req)
        req.task = asyncio.create_task(self._wait(req, answer), name=f"maintenance {req.id}")
        return req

    def close(self) -> None:
        for req in self._requests.values():
            if req.task is not None:
                req.task.cancel()

    # ------------------------------------------------------------------ reads
    def get(self, request_id: str) -> MaintenanceRequest | None:
        return self._requests.get(request_id)

    def list(self) -> list[MaintenanceRequest]:
        """Every request held, newest first."""
        self._sweep()
        return sorted(reversed(self._requests.values()), key=lambda r: r.created, reverse=True)

    # ------------------------------------------------------------------ internals
    async def _wait(self, req: MaintenanceRequest, answer: asyncio.Future[dict[str, Any]]) -> None:
        try:
            async with asyncio.timeout(self.limit):
                resp = await answer
        except TimeoutError:
            self._end(req, "unknown", None)
            return
        if resp.get("status") == "ok":
            self._end(req, "ok", None)
            return
        text = resp.get("error")
        self._end(req, "error", text if isinstance(text, str) else "request failed")

    def _end(self, req: MaintenanceRequest, status: Status, error: str | None) -> None:
        req.status = status
        req.error = error
        req.deadline = None
        req.ended = utcnow()
        req.task = None
        log.info(
            "%s of %s ended %s%s", req.action, req.device, status, f": {error}" if error else ""
        )
        self._announce(req)

    def _announce(self, req: MaintenanceRequest) -> None:
        self._sweep()
        self.bus.publish("maintenance", req.out(error=False))

    def _sweep(self) -> None:
        cutoff = utcnow() - timedelta(seconds=self.keep_ended)
        for key, req in list(self._requests.items()):
            if req.ended is not None and req.ended < cutoff:
                del self._requests[key]
