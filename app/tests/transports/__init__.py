# SPDX-License-Identifier: Apache-2.0
"""Throwaway transports for the core's tests (docs/specs/transports.md, Phase 2a), and helpers
that send the core one event each through them. Core tests pass them to ``create_app``
explicitly and name them in ``Settings.transports``; discovery never finds them."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from .bench import transport as BENCH
from .bench_other import transport as BENCH_OTHER

__all__ = [
    "BENCH",
    "BENCH_OTHER",
    "FakeClient",
    "available",
    "failed",
    "listed",
    "report",
    "seen",
    "send",
]


class FakeClient:
    """Stands in for aiomqtt's client: records each publish, or raises when told to."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.fail: Exception | None = None

    async def publish(self, topic: str, payload: str | bytes, qos: int = 0) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append((topic, json.loads(payload)))


def send(c: TestClient, topic: str, payload: Any) -> None:
    """Hand one message to the connection subscribed to its topic, as if the broker sent it."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    c.portal.call(c.app.state.svc.transports.handle, topic, raw)  # type: ignore[attr-defined]


def _base(device_id: str, transport: str | None) -> str:
    if transport is not None:
        return {"bench": "bench", "bench_other": "spare"}[transport]
    return "spare" if device_id.startswith("spare:") else "bench"


def seen(
    c: TestClient,
    device_id: str,
    name: str | None = None,
    *,
    specs: dict[str, dict[str, Any]] | None = None,
    replaces: str | None = None,
    model: str | None = None,
    transport: str | None = None,
) -> None:
    body: dict[str, Any] = {"id": device_id, "name": name or device_id.split(":", 1)[1]}
    if specs is not None:
        body["specs"] = specs
    if replaces is not None:
        body["replaces"] = replaces
    if model is not None:
        body["model"] = model
    send(c, f"{_base(device_id, transport)}/seen", body)


def listed(c: TestClient, ids: list[str], transport: str = "bench") -> None:
    send(c, f"{_base('', transport)}/list", {"ids": ids})


def report(
    c: TestClient,
    device_id: str,
    values: dict[str, Any],
    *,
    name: str | None = None,
    republish: bool = False,
    transport: str | None = None,
) -> None:
    body: dict[str, Any] = {"id": device_id, "values": values, "republish": republish}
    if name is not None:
        body["name"] = name
    send(c, f"{_base(device_id, transport)}/state", body)


def available(
    c: TestClient, device_id: str, state: str = "online", *, transport: str | None = None
) -> None:
    send(c, f"{_base(device_id, transport)}/availability", {"id": device_id, "state": state})


def failed(c: TestClient, device_id: str, request: str, *, transport: str | None = None) -> None:
    send(c, f"{_base(device_id, transport)}/failed", {"id": device_id, "request": request})
