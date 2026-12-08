# SPDX-License-Identifier: Apache-2.0
"""Device commands tracked until a state message shows them applied (ADR-0023, phase 1).

Spec: docs/specs/command-tracking.md. Intents live in memory only; a restart drops them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from .storage.repo import utcnow

if TYPE_CHECKING:
    from .bus import Bus
    from .registry import Device, Registry

log = logging.getLogger(__name__)

Status = Literal["pending", "applied", "not_confirmed", "replaced"]
KEEP_ENDED = 300.0


@dataclass(eq=False)
class Intent:
    id: str
    device: str
    property: str
    value: Any
    max_sends: int
    created: datetime
    deadline: datetime | None
    status: Status = "pending"
    sends: int = 1
    ended: datetime | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def out(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "device": self.device,
            "property": self.property,
            "value": self.value,
            "status": self.status,
            "sends": self.sends,
            "max_sends": self.max_sends,
            "created": self.created.isoformat(),
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "ended": self.ended.isoformat() if self.ended else None,
        }


def matches(dev: Device, prop: str, wanted: Any, reported: Any) -> bool:
    """True when ``reported`` is the value ``wanted`` asked for (the spec's Matching value).

    Values the property reads as numbers compare as numbers; any other pair compares by JSON
    encoding, so a number never matches a string.
    """
    spec = dev.spec(prop, reported)
    a = spec.to_value(wanted) if spec else None
    b = spec.to_value(reported) if spec else None
    if a is not None and b is not None:
        return a == b
    return json.dumps(wanted, sort_keys=True) == json.dumps(reported, sort_keys=True)


class CommandTracker:
    """Holds every intent, resends the pending ones and ends them."""

    def __init__(
        self,
        registry: Registry,
        bus: Bus,
        send: Callable[[str, dict[str, Any]], Awaitable[None]],
        resend_after: float,
        max_sends: int,
    ) -> None:
        self.registry = registry
        self.bus = bus
        self.send = send
        self.resend_after = resend_after
        self.max_sends = max_sends
        self.keep_ended = KEEP_ENDED
        self._intents: dict[str, Intent] = {}

    # ------------------------------------------------------------------ changes
    def record(self, device: str, prop: str, value: Any) -> Intent:
        """Track a command whose first send has just been published.

        Callers record with no await between the publish and this call.
        """
        self.replace(device, prop)
        now = utcnow()
        it = Intent(
            id=str(uuid.uuid4()),
            device=device,
            property=prop,
            value=value,
            max_sends=self.max_sends,
            created=now,
            deadline=now + timedelta(seconds=self.resend_after),
        )
        self._intents[it.id] = it
        self._announce(it)
        it.task = asyncio.create_task(self._resend(it), name=f"command {it.id}")
        return it

    def replace(self, device: str, prop: str) -> None:
        """End the pending intent for this device and property, if any, as replaced."""
        for it in list(self._intents.values()):
            if it.status == "pending" and it.device == device and it.property == prop:
                self._end(it, "replaced")

    def observe(self, dev: Device, payload: dict[str, Any]) -> None:
        """Apply each pending intent for ``dev`` that a state message matches."""
        for it in list(self._intents.values()):
            if (
                it.status == "pending"
                and it.device == dev.id
                and it.property in payload
                and matches(dev, it.property, it.value, payload[it.property])
            ):
                self._end(it, "applied")

    def close(self) -> None:
        for it in self._intents.values():
            if it.task is not None:
                it.task.cancel()

    # ------------------------------------------------------------------ reads
    def pending(self, device: str, prop: str) -> Intent | None:
        """The pending intent for this device and property, if any."""
        return next(
            (
                it
                for it in self._intents.values()
                if it.status == "pending" and it.device == device and it.property == prop
            ),
            None,
        )

    def asks_for(self, dev: Device, prop: str, reported: Any) -> bool:
        """Whether a command Sensable sent asks for ``reported``: one pending, or one that ended not
        confirmed or replaced within the keep time (docs/specs/automations.md, Behavior 6)."""
        cutoff = utcnow() - timedelta(seconds=self.keep_ended)
        return any(
            it.device == dev.id
            and it.property == prop
            and (
                it.status == "pending"
                or (
                    it.status in ("not_confirmed", "replaced")
                    and it.ended is not None
                    and it.ended >= cutoff
                )
            )
            and matches(dev, prop, it.value, reported)
            for it in self._intents.values()
        )

    def get(self, intent_id: str) -> Intent | None:
        return self._intents.get(intent_id)

    def list(self) -> list[Intent]:
        """Every intent held, newest first."""
        self._sweep()
        return sorted(reversed(self._intents.values()), key=lambda i: i.created, reverse=True)

    # ------------------------------------------------------------------ internals
    async def _resend(self, it: Intent) -> None:
        while True:
            await asyncio.sleep(self.resend_after)
            if it.sends >= it.max_sends:
                self._end(it, "not_confirmed")
                return
            dev = self.registry.get(it.device)
            if dev is None or dev.removed or self.registry.settings.hidden(dev):
                self._end(it, "not_confirmed")
                return
            try:
                await self.send(dev.friendly_name, {it.property: it.value})
            except RuntimeError as exc:
                log.warning("resend of %s to %s failed: %s", it.property, it.device, exc)
                self._end(it, "not_confirmed")
                return
            it.sends += 1
            it.deadline = utcnow() + timedelta(seconds=self.resend_after)
            self._announce(it)

    def _end(self, it: Intent, status: Status) -> None:
        it.status = status
        it.deadline = None
        it.ended = utcnow()
        if it.task is not None and it.task is not asyncio.current_task():
            it.task.cancel()
        it.task = None
        self._announce(it)

    def _announce(self, it: Intent) -> None:
        self._sweep()
        self.bus.publish("command", it.out())

    def _sweep(self) -> None:
        cutoff = utcnow() - timedelta(seconds=self.keep_ended)
        for key, it in list(self._intents.items()):
            if it.ended is not None and it.ended < cutoff:
                del self._intents[key]
