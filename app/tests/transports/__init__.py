# SPDX-License-Identifier: Apache-2.0
"""Throwaway transports for the core's tests (docs/specs/transports.md, Phase 2a), and helpers
that send the core one event each through them. Core tests pass them to ``create_app``
explicitly and name them in ``Settings.transports``; discovery never finds them.

``DEVICES`` is the test site's devices, as the bench transport describes them
(``fixtures/devices.json``); ``ID`` maps each one's name to its ID, and ``devices`` lists them all.
Each helper takes ``at`` for the time the core receives the message; ``message`` gives the topic
and payload for a test that awaits ``Transports.handle`` itself."""

from __future__ import annotations

import json
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from .bench import transport as BENCH
from .bench_other import transport as BENCH_OTHER

__all__ = [
    "BENCH",
    "BENCH_OTHER",
    "DEVICES",
    "ID",
    "TRANSPORTS",
    "FakeClient",
    "available",
    "devices",
    "failed",
    "listed",
    "message",
    "report",
    "seen",
    "send",
]

TRANSPORTS = [BENCH, BENCH_OTHER]
DEVICES: list[dict[str, Any]] = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "devices.json").read_text()
)
ID: dict[str, str] = {d["name"]: d["id"] for d in DEVICES}


class FakeClient:
    """Stands in for aiomqtt's client: records each publish, or raises when told to."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.fail: Exception | None = None

    async def publish(self, topic: str, payload: str | bytes, qos: int = 0) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append((topic, json.loads(payload)))


def send(
    c: TestClient, topic: str, payload: Any, at: datetime | None = None, *, retained: bool = False
) -> None:
    """Hand one message to the connection subscribed to its topic, as if the broker sent it;
    ``retained`` is its retain flag."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    handle = c.app.state.svc.transports.handle  # type: ignore[attr-defined]
    if retained:
        c.portal.call(partial(handle, topic, raw, at, retained=True))
    else:
        c.portal.call(handle, topic, raw, at)


def devices(c: TestClient, only: list[str] | None = None) -> None:
    """Describe the test site's devices, or those named in ``only``, and list them."""
    chosen = [d for d in DEVICES if only is None or d["name"] in only]
    for d in chosen:
        send(c, "bench/seen", d)
    listed(c, [d["id"] for d in chosen])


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


def message(
    device_id: str,
    values: dict[str, Any],
    *,
    name: str | None = None,
    republish: bool = False,
    transport: str | None = None,
) -> tuple[str, bytes]:
    """The topic and payload of a report, for ``Transports.handle``."""
    body: dict[str, Any] = {"id": device_id, "values": values, "republish": republish}
    if name is not None:
        body["name"] = name
    return f"{_base(device_id, transport)}/state", json.dumps(body).encode()


def report(
    c: TestClient,
    device_id: str,
    values: dict[str, Any],
    *,
    at: datetime | None = None,
    name: str | None = None,
    republish: bool = False,
    transport: str | None = None,
) -> None:
    topic, raw = message(device_id, values, name=name, republish=republish, transport=transport)
    send(c, topic, raw, at)


def available(
    c: TestClient,
    device_id: str,
    state: str = "online",
    *,
    at: datetime | None = None,
    transport: str | None = None,
) -> None:
    send(
        c,
        f"{_base(device_id, transport)}/availability",
        {"id": device_id, "state": state},
        at,
    )


def failed(c: TestClient, device_id: str, request: str, *, transport: str | None = None) -> None:
    send(c, f"{_base(device_id, transport)}/failed", {"id": device_id, "request": request})
