# SPDX-License-Identifier: Apache-2.0
"""A rule's levels (docs/specs/alerts-switch.md, Behaviors 4 to 6)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.config import Settings
from sensable.push import generate_vapid_pem

from .test_alert_settings import H, _events, _level, _rule, _stack, _svc, _switch, _temp

T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)
GH = "zigbee:0xa4c1380000000001"


@pytest.fixture
def c(settings: Settings) -> Iterator[TestClient]:
    with _stack(settings) as client:
        _switch(client)
        yield client


def _add(c: TestClient, **over: Any) -> dict[str, Any]:
    r = c.post("/api/v1/alert-rules", json=_rule(**over), headers=H)
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _seen(events: list[Any]) -> list[tuple[str, str]]:
    return [(e.kind, e.severity) for e in events if e.rule.id == "greenhouse-heat"]


BELOW = {
    "direction": "below",
    "levels": {"info": _level(True, 10), "warning": _level(True, 5), "critical": _level(True, 0)},
}


@pytest.mark.parametrize(
    ("over", "ramp", "ease", "clear"),
    [
        ({}, [26, 31, 36], 28.5, 20),
        (BELOW, [9, 4, -1], 6.5, 15),
    ],
)
def test_levels_escalate_ease_and_resolve(
    c: TestClient, over: dict[str, Any], ramp: list[float], ease: float, clear: float
) -> None:
    events = _events(c)
    _add(c, **over)
    for i, v in enumerate(ramp):
        _temp(c, v, T0 + timedelta(minutes=i))
    assert _seen(events) == [("fired", "info"), ("escalated", "warning"), ("escalated", "critical")]
    _temp(c, ease, T0 + timedelta(minutes=5))  # back past critical and warning in one reading
    assert _seen(events)[3:] == [("eased", "info")]
    _temp(c, clear, T0 + timedelta(minutes=6))
    assert _seen(events)[4:] == [("resolved", "critical")]  # at the peak
    assert c.get("/api/v1/alerts").json() == []


def test_inside_the_hysteresis_band_the_level_holds(c: TestClient) -> None:
    events = _events(c)
    _add(c)
    _temp(c, 36, T0)
    _temp(c, 34.5, T0 + timedelta(minutes=1))  # below 35 but not back past 35 - 1
    assert _seen(events) == [("fired", "critical")]
    assert [a["severity"] for a in c.get("/api/v1/alerts").json()] == ["critical"]


def test_a_straight_drop_resolves_without_easing(c: TestClient) -> None:
    events = _events(c)
    _add(c)
    _temp(c, 36, T0)
    _temp(c, 20, T0 + timedelta(minutes=1))
    assert _seen(events) == [("fired", "critical"), ("resolved", "critical")]


def test_hold_delays_only_the_first_firing(c: TestClient) -> None:
    events = _events(c)
    _add(c, hold="10m")
    _temp(c, 31, T0)
    pending = c.get("/api/v1/alerts").json()
    assert [(a["state"], a["severity"]) for a in pending] == [("pending", "warning")]
    _temp(c, 36, T0 + timedelta(minutes=5))  # escalating while pending keeps the clock
    assert _seen(events) == []
    c.portal.call(_svc(c).alerts.tick, T0 + timedelta(minutes=10))
    assert _seen(events) == [("fired", "critical")]
    _temp(c, 26, T0 + timedelta(minutes=11))
    _temp(c, 36, T0 + timedelta(minutes=12))  # escalation while firing is immediate
    assert _seen(events)[1:] == [("eased", "info"), ("escalated", "critical")]


def test_a_level_turned_off_is_skipped(c: TestClient) -> None:
    events = _events(c)
    levels = {"info": _level(True, 25), "warning": _level(False, 30), "critical": _level(True, 35)}
    _add(c, levels=levels)
    _temp(c, 31, T0)
    _temp(c, 36, T0 + timedelta(minutes=1))
    assert _seen(events) == [("fired", "info"), ("escalated", "critical")]


def test_escalation_resets_the_reminder_clock(c: TestClient) -> None:
    events = _events(c)
    _add(c, repeat="1h")
    tick = _svc(c).alerts.tick
    _temp(c, 26, T0)
    _temp(c, 31, T0 + timedelta(minutes=50))
    c.portal.call(tick, T0 + timedelta(hours=1, minutes=5))
    assert _seen(events) == [("fired", "info"), ("escalated", "warning")]
    c.portal.call(tick, T0 + timedelta(hours=1, minutes=51))
    assert _seen(events)[2:] == [("reminder", "warning")]
    stored = c.get("/api/v1/alert-events", params={"device_id": GH}).json()["items"]
    assert stored[0]["title"] == "Still active: Greenhouse heat"


def test_events_are_stored_with_their_titles(c: TestClient) -> None:
    _add(c)
    _temp(c, 31, T0)
    _temp(c, 36, T0 + timedelta(minutes=1))
    _temp(c, 26, T0 + timedelta(minutes=2))
    _temp(c, 20, T0 + timedelta(minutes=3))
    r = c.get("/api/v1/alert-events", params={"device_id": GH})
    assert r.status_code == 200, r.text
    got = [(e["kind"], e["severity"], e["title"]) for e in reversed(r.json()["items"])]
    assert got == [
        ("fired", "warning", "Greenhouse heat"),
        ("escalated", "critical", "Greenhouse heat: now critical"),
        ("eased", "info", "Greenhouse heat: now info"),
        ("resolved", "critical", "Resolved: Greenhouse heat"),
    ]


def _pushes(c: TestClient) -> list[dict[str, Any]]:
    svc = _svc(c)
    n = svc.notifier
    n.private_pem = generate_vapid_pem()
    sent: list[dict[str, Any]] = []

    async def fake_send(sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal") -> bool:
        sent.append({**msg, "urgency": urgency})
        return True

    n.send = fake_send
    c.get("/api/v1/me")
    user = c.portal.call(svc.storage.ensure_user, "admin@example.com", None)
    c.portal.call(
        svc.storage.add_push_subscription, user["id"], "https://push.example.net/a", "p", "a", "UA"
    )
    return sent


def test_push_follows_the_level(c: TestClient) -> None:
    sent = _pushes(c)
    _add(c)
    _temp(c, 26, T0)  # info: below the default minimum severity, warning
    _temp(c, 36, T0 + timedelta(minutes=1))
    _temp(c, 31, T0 + timedelta(minutes=2))  # eased to warning, which passes the minimum: no push
    _temp(c, 20, T0 + timedelta(minutes=3))
    got = [(m["title"], m["severity"], m["urgency"], m["require_interaction"]) for m in sent]
    assert got == [
        ("Greenhouse heat: now critical", "critical", "high", True),
        ("Resolved: Greenhouse heat", "critical", "high", False),
    ]
    assert "(above 35" in sent[0]["body"]


def test_push_takes_the_cap_from_the_settings(c: TestClient) -> None:
    sent = _pushes(c)
    _add(c)
    assert (
        c.patch(
            "/api/v1/alerts/settings", json={"max_notifications_per_hour": 1}, headers=H
        ).status_code
        == 200
    )
    for _ in range(2):
        _temp(c, 36, T0)
        _temp(c, 20, T0)
    assert len(sent) == 1


def test_alert_events_returns_the_new_kinds(c: TestClient) -> None:
    _add(c)
    _temp(c, 31, T0)
    _temp(c, 36, T0 + timedelta(minutes=1))
    _temp(c, 26, T0 + timedelta(minutes=2))
    r = c.get("/api/v1/alert-events")
    assert r.status_code == 200, r.text
    assert {"escalated", "eased"} <= {e["kind"] for e in r.json()["items"]}


def test_a_pending_alerts_raised_level_survives_a_restart(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        _add(c, hold="10m")
        _temp(c, 26, T0)
        _temp(c, 36, T0 + timedelta(minutes=1))
    with _stack(settings) as c:
        c.portal.call(_svc(c).alerts.tick, T0 + timedelta(minutes=10))
        stored = c.get("/api/v1/alert-events", params={"device_id": GH}).json()["items"]
        assert [(e["kind"], e["severity"]) for e in stored] == [("fired", "critical")]
