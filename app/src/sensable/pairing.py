# SPDX-License-Identifier: Apache-2.0
"""Closing an open permit-join window when pairing is turned off.

docs/specs/pairing-off-closes-window.md.
"""

from __future__ import annotations

import asyncio
import logging

from .features import Features
from .ingest import Ingest
from .registry import Registry
from .storage.repo import Storage

log = logging.getLogger(__name__)

REASON = "pairing turned off"


class PairingCloser:
    """A `Features` listener that closes the join window when an update turns pairing off."""

    def __init__(
        self, ingest: Ingest, registry: Registry, storage: Storage, features: Features
    ) -> None:
        self.ingest = ingest
        self.registry = registry
        self.storage = storage
        self.features = features

    async def on_features(self, values: dict[str, bool], changed: dict[str, bool]) -> None:
        # Listeners run outside the features lock: a later update may have turned it back on.
        if changed.get("pairing") is not False or self.features.pairing:
            return
        if self.registry.bridge["state"] == "offline":
            return
        try:
            async with asyncio.timeout(self.ingest.request_timeout):
                resp = await self.ingest.bridge_request("permit_join", {"time": 0})
            result = "ok" if resp.get("status") == "ok" else "error"
        except RuntimeError:
            result = "unreachable"
        except TimeoutError:
            result = "timeout"
        detail = {"time": 0, "reason": REASON, "result": result}
        await self.storage.audit("sensable", "bridge.permit_join", None, detail)
        if result != "ok":
            log.warning("could not close the permit-join window", extra={"result": result})
