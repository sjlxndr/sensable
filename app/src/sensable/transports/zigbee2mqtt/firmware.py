# SPDX-License-Identifier: Apache-2.0
"""Zigbee2MQTT's firmware status and its OTA answers (docs/specs/firmware-updates.md,
Behaviors 4 and 5).

Zigbee2MQTT puts each device's OTA state in the device's own state, under ``update``, and answers
``bridge/request/device/ota_update/check`` and ``/update`` on the matching response topic.
"""

from __future__ import annotations

import math
from typing import Any

from ...transports import FirmwareAnswer, FirmwareStatus

STATES = {
    "idle": "current",
    "available": "available",
    "scheduled": "scheduled",
    "updating": "updating",
}
VERSION_MAX = 64
TEXT_MAX = 2000


def _number(v: Any) -> float | None:
    """A finite number other than a boolean, else None."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _version(v: Any) -> str | None:
    if isinstance(v, str):
        return v[:VERSION_MAX]
    n = _number(v)
    return None if n is None else str(n)[:VERSION_MAX]


def _text(v: Any) -> str | None:
    return v[:TEXT_MAX] if isinstance(v, str) else None


def status_of(update: Any) -> FirmwareStatus | None:
    """The neutral status of a device's ``update`` state; None unless it has a known state."""
    if not isinstance(update, dict):
        return None
    raw = update.get("state")
    state = STATES.get(raw) if isinstance(raw, str) else None
    if state is None:
        return None
    progress = remaining = None
    if state == "updating":
        p = _number(update.get("progress"))
        progress = None if p is None else min(max(p, 0), 100)
        r = _number(update.get("remaining"))
        remaining = None if r is None else max(round(r), 0)
    return FirmwareStatus(
        state=state,  # type: ignore[arg-type]
        installed=_version(update.get("installed_version")),
        available=_version(update.get("latest_version")),
        progress=progress,
        remaining=remaining,
        notes=_text(update.get("latest_release_notes")),
        source=_text(update.get("latest_source")),
    )


def answer_of(resp: dict[str, Any]) -> FirmwareAnswer:
    """The neutral answer of a response on ``bridge/response/device/ota_update/...``."""
    ok = resp.get("status") == "ok"
    error = None
    if not ok:
        text = resp.get("error")
        error = text[:TEXT_MAX] if isinstance(text, str) else "request failed"
    data = resp.get("data")
    found = data.get("update_available") if isinstance(data, dict) else None
    return FirmwareAnswer(ok, error, found if isinstance(found, bool) else None)
