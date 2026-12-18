# SPDX-License-Identifier: Apache-2.0
"""Web Push (RFC 8030) with VAPID (RFC 8292); payload encryption (RFC 8291) by pywebpush."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from prometheus_client import Counter
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from .alerts import title
from .config import Role

if TYPE_CHECKING:
    from .alert_config import AlertConfig
    from .alerts import AlertEvent
    from .config import Settings, SiteConfig
    from .storage.repo import Storage
    from .transports import PairingOpened

log = logging.getLogger(__name__)

PUSH_SENT = Counter("sensable_push_total", "Web Push deliveries", ["result"])

SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
PAIRING_EVERY = 60  # seconds: at most one pairing push per transport (docs/specs/pairing-push.md)

# The browser push services a subscription may point at (docs/specs/push-endpoints.md): exact
# hosts, and domains any subdomain of which is allowed.
PUSH_HOSTS = frozenset({"fcm.googleapis.com", "updates.push.services.mozilla.com"})
PUSH_DOMAINS = frozenset({"push.apple.com", "notify.windows.com"})


def push_service(endpoint: str) -> bool:
    """Whether ``endpoint``, as normalized, stored and sent, is on a browser push service."""
    url = urlsplit(endpoint)
    if url.scheme != "https" or "@" in url.netloc or url.port not in (None, 443):
        return False
    host = url.hostname or ""
    if host in PUSH_HOSTS:
        return True
    for domain in PUSH_DOMAINS:
        sub = host.removesuffix("." + domain)
        if sub != host and all(sub.split(".")):
            return True
    return False


def push_session() -> requests.Session:
    """A session for one send, which a push service's answer cannot redirect elsewhere."""
    session = requests.Session()
    session.max_redirects = 0
    return session


DEFAULT_PREFS: dict[str, Any] = {
    "units": None,  # None → site default
    "push": {
        "enabled": True,  # takes effect only once the user subscribes a browser
        "min_severity": "warning",
        "resolved": True,
        "muted_rules": [],
        "muted_locations": [],
        "sticky_critical": True,
    },
    "display": {"theme": "system", "clock": None, "range_hours": 24},
}
NESTED = ("push", "display")


def merged_prefs(
    stored: dict[str, Any] | None, defaults: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Each key from ``stored``, else from ``defaults`` (the site's, by group), else from
    `DEFAULT_PREFS`."""
    stored = stored or {}
    nested = {k: {**DEFAULT_PREFS[k], **defaults.get(k, {}), **stored.get(k, {})} for k in NESTED}
    return {**DEFAULT_PREFS, **stored, **nested}


def patched_prefs(stored: dict[str, Any] | None, patch: dict[str, Any]) -> dict[str, Any]:
    """``patch``, a subset of the preference keys, over the stored preferences: only keys the
    user has set, so the site's defaults reach the rest (docs/specs/site-settings.md)."""
    stored = stored or {}
    nested = {k: {**stored.get(k, {}), **patch[k]} for k in NESTED if k in patch}
    return {**stored, **patch, **nested}


def generate_vapid_pem() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def vapid_public_key(pem: bytes) -> str:
    """Uncompressed P-256 point, base64url, as the browser's ``applicationServerKey`` wants."""
    key = serialization.load_pem_private_key(pem, password=None)
    assert isinstance(key, ec.EllipticCurvePrivateKey)
    raw = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def format_value(value: float | None, unit: str | None, units_pref: str) -> str:
    if value is None:
        return ""
    if unit == "°C" and units_pref == "fahrenheit":
        return f"{value * 9 / 5 + 32:.1f} °F"
    if unit == "°C":
        return f"{value:.1f} °C"
    return f"{value:g} {unit}".strip() if unit else f"{value:g}"


def render(ev: AlertEvent, units_pref: str) -> dict[str, Any]:
    r = ev.rule
    where = f"{ev.label}" + (f" ({ev.location})" if ev.location else "")
    if r.kind == "offline":
        body = f"{where} is offline." if ev.kind != "resolved" else f"{where} is back online."
    elif r.kind == "stale":
        body = (
            f"{where} has not reported recently."
            if ev.kind != "resolved"
            else f"{where} is reporting again."
        )
    elif r.kind == "firmware":
        body = (
            f"{where}: a firmware update is available."
            if ev.kind != "resolved"
            else f"{where}: no firmware update is waiting now."
        )
    elif r.kind == "automation":
        if ev.kind == "resolved":
            body = f"{where}: no automation is waiting on it now"
        elif ev.kind == "reminder":
            body = f"{where} has still not followed its automation"
        else:
            body = f"{where}: {r.property} has not followed its automation"
    else:
        val = format_value(ev.value, ev.unit, units_pref)
        limit = format_value(r.value_of(ev.severity), ev.unit, units_pref)
        body = f"{where}: {r.property} {val}" + (
            f" ({r.direction} {limit})" if ev.kind != "resolved" else " — back in range"
        )
    return {
        "title": title(ev.kind, r.name, ev.severity),
        "body": body,
        "tag": f"{r.id}|{ev.device.id}",  # replaces the previous notification for this alert
        "severity": ev.severity,
        "kind": ev.kind,
        "url": f"/devices/{quote(ev.device.id, safe='')}",
        "ts": ev.ts.isoformat(),
    }


class Notifier:
    def __init__(
        self,
        settings: Settings,
        cfg: SiteConfig,
        storage: Storage,
        conf: AlertConfig,
        defaults: Callable[[], dict[str, dict[str, Any]]],
        site_unit: Callable[[], str],
        allowed: Callable[[], set[str]],
        roles: Callable[[str], frozenset[Role] | None],
    ) -> None:
        self.cfg = cfg
        self.conf = conf
        self.storage = storage
        self.defaults = defaults  # the site's default preferences in force
        self.site_unit = site_unit  # the site's temperature unit in force
        self.allowed = allowed  # the emails in force, lowercased (docs/specs/users-in-zbui.md)
        self.roles = roles  # an email's roles in force, None when it is not in force
        self.private_pem: bytes | None = None
        self.public_key: str | None = None
        if settings.vapid_private_key_file and Path(settings.vapid_private_key_file).exists():
            self.private_pem = Path(settings.vapid_private_key_file).read_bytes()
            self.public_key = vapid_public_key(self.private_pem)
            self.vapid = Vapid.from_pem(self.private_pem)
        self.subject = settings.vapid_subject or settings.public_origin
        self._sent: dict[str, deque[float]] = defaultdict(deque)
        self._suppressed: dict[str, int] = defaultdict(int)
        # (transport title, opener) -> monotonic time of the last pairing push that went out
        self._pairing_sent: dict[tuple[str, str | None], float] = {}

    @property
    def enabled(self) -> bool:
        return self.private_pem is not None

    def _allowed(self, user_id: str) -> bool:
        window = self._sent[user_id]
        now = time.monotonic()
        while window and now - window[0] > 3600:
            window.popleft()
        if len(window) >= self.conf.cap:
            self._suppressed[user_id] += 1
            return False
        window.append(now)
        return True

    async def on_alert(self, ev: AlertEvent) -> None:
        if not self.enabled or ev.kind == "eased":
            return
        if ev.kind == "escalated" and ev.acknowledged and ev.severity != "critical":
            return
        allow = self.allowed()
        for user in await self.storage.list_users():
            if user["email"] not in allow:
                continue  # removed from the allowlist: never notify
            prefs = merged_prefs(user.get("prefs"), self.defaults())
            p = prefs["push"]
            if not p["enabled"]:
                continue
            if SEVERITY_RANK.get(ev.severity, 1) < SEVERITY_RANK.get(p["min_severity"], 1):
                continue
            if ev.kind == "resolved" and not p["resolved"]:
                continue
            if ev.rule.id in p["muted_rules"]:
                continue
            if ev.location_path.intersection(p["muted_locations"]):
                continue
            subs = await self.storage.list_push_subscriptions(user["id"])
            if not subs or not self._allowed(user["id"]):
                continue
            msg = render(ev, prefs["units"] or self.site_unit())
            msg["require_interaction"] = (
                ev.severity == "critical" and ev.kind != "resolved" and p["sticky_critical"]
            )
            extra = self._suppressed.pop(user["id"], 0)
            if extra:
                msg["body"] += f" (+{extra} more alerts suppressed by rate limit)"
            urgency = "high" if ev.severity == "critical" else "normal"
            for sub in subs:
                await self.send(sub, msg, urgency=urgency)

    async def on_pairing(self, transport: str, ev: PairingOpened) -> None:
        """Push to every admin but the opener that ``transport``'s join window opened
        (docs/specs/pairing-push.md); outside the alert filters and the alert cap."""
        if not self.enabled:
            return
        now = time.monotonic()
        opener = ev.opener.lower() if ev.opener else None
        last = self._pairing_sent.get((transport, opener))
        if last is not None and now - last < PAIRING_EVERY:
            log.info(
                "pairing opened again within a minute; no push", extra={"transport": transport}
            )
            return
        sent = False
        msg = {
            "title": "Pairing opened",
            "body": f"{transport} is letting new devices join. If you did not open it, close it.",
            "url": "/devices",
        }
        for user in await self.storage.list_users():
            roles = self.roles(user["email"])  # None for a user no longer in force: never notify
            if roles is None or Role.admin not in roles or user["email"] == opener:
                continue
            if not merged_prefs(user.get("prefs"), self.defaults())["push"]["enabled"]:
                continue
            for sub in await self.storage.list_push_subscriptions(user["id"]):
                await self.send(sub, msg)
                sent = True
        if sent:
            self._pairing_sent[(transport, opener)] = now

    async def send(
        self, sub: dict[str, Any], message: dict[str, Any], urgency: str = "normal"
    ) -> bool:
        assert self.private_pem is not None
        if not push_service(sub["endpoint"]):
            PUSH_SENT.labels("error").inc()
            await self.storage.delete_push_subscription(sub["id"])
            log.warning(
                "push endpoint is not a browser push service; removed", extra={"sub": sub["id"]}
            )
            return False
        info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
        try:
            await asyncio.to_thread(self._post, info, json.dumps(message), urgency)
        except WebPushException as exc:
            status = getattr(exc.response, "status_code", None)
            if status in (404, 410):  # RFC 8030 §7.3: subscription gone
                PUSH_SENT.labels("expired").inc()
                await self.storage.delete_push_subscription(sub["id"])
                log.info("push subscription expired; removed", extra={"sub": sub["id"]})
            else:
                PUSH_SENT.labels("error").inc()
                log.warning("push failed", extra={"sub": sub["id"], "status": status})
            return False
        except Exception:
            PUSH_SENT.labels("error").inc()
            log.exception("push failed", extra={"sub": sub["id"]})
            return False
        PUSH_SENT.labels("ok").inc()
        await self.storage.touch_push_subscription(sub["id"])
        return True

    def _post(self, info: dict[str, Any], data: str, urgency: str) -> None:
        session = push_session()
        try:
            webpush(
                subscription_info=info,
                data=data,
                vapid_private_key=self.vapid,
                vapid_claims={"sub": self.subject},
                ttl=24 * 3600,
                headers={"Urgency": urgency},
                timeout=10,
                requests_session=session,
            )
        finally:
            session.close()
