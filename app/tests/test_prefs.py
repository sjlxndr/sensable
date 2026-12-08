# SPDX-License-Identifier: Apache-2.0
"""Per-user preferences, the rule list Settings mutes from, and sticky critical pushes
(docs/specs/user-prefs.md)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.push import generate_vapid_pem

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

H = {"X-Requested-With": "sensable", "Origin": "https://sensable.test"}
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)

DEFAULTS = {
    "units": None,
    "push": {
        "enabled": True,
        "min_severity": "warning",
        "resolved": True,
        "muted_rules": [],
        "muted_locations": [],
        "sticky_critical": True,
    },
    "display": {"theme": "system", "clock": None, "range_hours": 24},
}


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(settings, cfg or site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        yield c


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def prefs(c: TestClient) -> dict[str, Any]:
    r = c.get("/api/v1/me")
    assert r.status_code == 200
    return r.json()["prefs"]  # type: ignore[no-any-return]


# ---------------------------------------------------------------- stored shape
def test_prefs_stored_before_the_change_read_back_every_default(client: TestClient) -> None:
    client.get("/api/v1/me")
    s = svc(client)
    user = client.portal.call(s.storage.ensure_user, "admin@example.com", None)  # type: ignore[union-attr]
    old = {"units": "fahrenheit", "push": {"enabled": False, "min_severity": "critical"}}
    client.portal.call(s.storage.set_prefs, user["id"], old)  # type: ignore[union-attr]
    want = {**DEFAULTS, "units": "fahrenheit"}
    want["push"] = {**DEFAULTS["push"], "enabled": False, "min_severity": "critical"}
    assert prefs(client) == want


def test_put_round_trips_every_new_key(client: TestClient) -> None:
    body = {
        "units": None,
        "push": {**DEFAULTS["push"], "sticky_critical": False},
        "display": {"theme": "dark", "clock": "24h", "range_hours": 720},
    }
    r = client.put("/api/v1/me/preferences", json=body, headers=H)
    assert r.status_code == 200
    assert prefs(client) == body


BAD = [
    {"display": {"theme": "blue"}},
    {"display": {"clock": "13h"}},
    {"display": {"range_hours": 48}},
    {"display": {"range_hours": "24"}},
    {"display": {"font": "large"}},
    {"push": {"sticky_critical": "yes"}},
]


@pytest.mark.parametrize("body", BAD)
@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_out_of_shape_values_are_refused(client: TestClient, method: str, body: Any) -> None:
    before = prefs(client)
    r = client.request(method, "/api/v1/me/preferences", json=body, headers=H)
    assert r.status_code == 422, r.text
    assert prefs(client) == before


@pytest.mark.parametrize("body", [{"colour": "red"}, {"push": {"mute": ["x"]}}])
@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_unknown_keys_are_refused_at_every_level(
    client: TestClient, method: str, body: Any
) -> None:
    r = client.request(method, "/api/v1/me/preferences", json=body, headers=H)
    assert r.status_code == 422, r.text


def test_patch_changes_only_what_it_names(client: TestClient) -> None:
    put = {
        "units": "fahrenheit",
        "push": {**DEFAULTS["push"], "muted_rules": ["stale"], "muted_locations": ["porch"]},
        "display": {"theme": "light", "clock": "12h", "range_hours": 168},
    }
    assert client.put("/api/v1/me/preferences", json=put, headers=H).status_code == 200
    r = client.patch("/api/v1/me/preferences", json={"display": {"range_hours": 8760}}, headers=H)
    assert r.status_code == 200
    want = {**put, "display": {**put["display"], "range_hours": 8760}}
    assert r.json() == want
    assert prefs(client) == want


def test_six_hours_is_a_range(client: TestClient) -> None:
    r = client.patch("/api/v1/me/preferences", json={"display": {"range_hours": 6}}, headers=H)
    assert r.status_code == 200, r.text
    assert prefs(client)["display"]["range_hours"] == 6


def test_patch_sets_units_back_to_the_site_default(client: TestClient) -> None:
    client.patch("/api/v1/me/preferences", json={"units": "fahrenheit"}, headers=H)
    r = client.patch("/api/v1/me/preferences", json={"units": None}, headers=H)
    assert r.status_code == 200
    assert prefs(client)["units"] is None


def test_patch_needs_the_csrf_header(client: TestClient) -> None:
    body = {"display": {"theme": "dark"}}
    assert client.patch("/api/v1/me/preferences", json=body).status_code == 403
    assert prefs(client)["display"]["theme"] == "system"


# ---------------------------------------------------------------- GET /alert-rules
RULES = [
    {"id": "offline", "name": "Device offline", "kind": "offline", "severity": "warning"},
    {"id": "stale", "name": "No recent data", "kind": "stale", "severity": "warning"},
    {"id": "battery-low", "name": "Battery low", "kind": "battery", "severity": "info"},
    {
        "id": "greenhouse-too-cold",
        "name": "Greenhouse too cold",
        "kind": "threshold",
        "severity": "warning",
    },
]


def test_alert_rules_lists_built_ins_then_config_rules(client: TestClient) -> None:
    viewer = {"X-Test-User": "viewer@example.com"}
    r = client.get("/api/v1/alert-rules", headers=viewer)
    assert r.status_code == 200
    assert r.json() == RULES


def test_alert_rules_leaves_out_built_ins_the_config_turns_off(settings: Settings) -> None:
    alerts = site_config().alerts.model_dump(by_alias=True, mode="json")
    alerts["defaults"] = {**alerts["defaults"], "offline": False, "battery_low": None}
    with stack(settings, site_config(alerts=alerts)) as c:
        assert c.get("/api/v1/alert-rules").json() == [RULES[1], RULES[3]]


def test_alert_rules_needs_a_signed_in_user(client: TestClient) -> None:
    assert client.get("/api/v1/alert-rules", headers={"X-Test-User": ""}).status_code == 401


# ---------------------------------------------------------------- sticky critical pushes
def _critical(settings: Settings, sticky: bool, kind: str) -> list[dict[str, Any]]:
    """The push messages one user gets for the critical greenhouse rule's firing or
    resolution, with ``push.sticky_critical`` set to ``sticky``."""
    alerts = site_config().alerts.model_dump(by_alias=True, mode="json")
    alerts["rules"][0]["severity"] = "critical"
    with stack(settings, site_config(alerts=alerts)) as c:
        n = svc(c).notifier
        n.private_pem = generate_vapid_pem()
        sent: list[dict[str, Any]] = []

        async def fake_send(
            sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal"
        ) -> bool:
            sent.append(msg)
            return True

        n.send = fake_send
        c.get("/api/v1/me")
        user = c.portal.call(svc(c).storage.ensure_user, "admin@example.com", None)  # type: ignore[union-attr]
        c.portal.call(  # type: ignore[union-attr]
            svc(c).storage.add_push_subscription,
            user["id"],
            "https://push.example.net/a",
            "p",
            "a",
            "UA",
        )
        body = {"push": {"sticky_critical": sticky}}
        assert c.patch("/api/v1/me/preferences", json=body, headers=H).status_code == 200

        def temp(v: float, at: datetime) -> None:
            c.portal.call(  # type: ignore[union-attr]
                svc(c).transports.handle,
                "zigbee2mqtt/greenhouse_th",
                f'{{"temperature": {v}}}'.encode(),
                at,
            )

        temp(3.0, T0)
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=11))  # type: ignore[union-attr]
        if kind == "resolved":
            temp(10.0, T0 + timedelta(minutes=12))
        return [m for m in sent if m["kind"] == kind]


@pytest.mark.parametrize("sticky", [True, False])
def test_a_firing_critical_push_is_sticky_only_by_preference(
    settings: Settings, sticky: bool
) -> None:
    [msg] = _critical(settings, sticky, "fired")
    assert msg["require_interaction"] is sticky


@pytest.mark.parametrize("sticky", [True, False])
def test_a_resolution_is_never_sticky(settings: Settings, sticky: bool) -> None:
    [msg] = _critical(settings, sticky, "resolved")
    assert msg["require_interaction"] is False


@pytest.mark.parametrize("sticky", [True, False])
def test_a_warning_is_never_sticky(client: TestClient, sticky: bool) -> None:
    feed(client, "zigbee2mqtt/bridge/devices", bridge_devices())
    n = svc(client).notifier
    n.private_pem = generate_vapid_pem()
    sent: list[dict[str, Any]] = []

    async def fake_send(sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal") -> bool:
        sent.append(msg)
        return True

    n.send = fake_send
    client.get("/api/v1/me")
    user = client.portal.call(svc(client).storage.ensure_user, "admin@example.com", None)  # type: ignore[union-attr]
    client.portal.call(  # type: ignore[union-attr]
        svc(client).storage.add_push_subscription,
        user["id"],
        "https://push.example.net/a",
        "p",
        "a",
        "UA",
    )
    body = {"push": {"sticky_critical": sticky}}
    assert client.patch("/api/v1/me/preferences", json=body, headers=H).status_code == 200
    client.portal.call(  # type: ignore[union-attr]
        svc(client).transports.handle,
        "zigbee2mqtt/greenhouse_plug/availability",
        b'{"state":"offline"}',
        T0,
    )
    [msg] = sent
    assert msg["title"] == "Device offline"
    assert msg["require_interaction"] is False
