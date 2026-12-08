# SPDX-License-Identifier: Apache-2.0
"""Acknowledging an alert for the whole site (docs/specs/alerts-ack.md)."""

import asyncio
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import select

from sensable.config import Settings
from sensable.storage.tables import alert_state

from .conftest import feed, site_config
from .test_alert_levels import _pushes
from .test_alert_settings import (
    GH,
    T0,
    H,
    T,
    _add,
    _audits,
    _body,
    _cfg,
    _events,
    _stack,
    _svc,
    _switch,
    _temp,
)

RULE = "greenhouse-heat"
KEY = f"{RULE}|{GH}"
OP = "op@example.com"
ADMIN = "admin@example.com"


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    box = [T0]
    monkeypatch.setattr("sensable.alerts.utcnow", lambda: box[0])
    return box


@pytest.fixture
def c(settings: Settings, clock: list[datetime]) -> Iterator[TestClient]:
    with _stack(settings) as client:
        _switch(client)
        yield client


def _ack(
    c: TestClient, span: Any = None, who: str = OP, rule: str = RULE, dev: str = GH
) -> Response:
    body = {"rule_id": rule, "device_id": dev, "for": span}
    return c.post("/api/v1/alerts/ack", json=body, headers={**H, "X-Test-User": who})


def _unack(c: TestClient, who: str = OP, rule: str = RULE, dev: str = GH) -> Response:
    body = {"rule_id": rule, "device_id": dev}
    return c.post("/api/v1/alerts/unack", json=body, headers={**H, "X-Test-User": who})


def _listed(c: TestClient, rule: str = RULE) -> dict[str, Any]:
    return next(a for a in c.get("/api/v1/alerts").json() if a["rule_id"] == rule)


def _acked(c: TestClient, rule: str = RULE) -> dict[str, Any] | None:
    ack: dict[str, Any] | None = _listed(c, rule)["acknowledged"]
    if ack is not None:
        ack["at"] = datetime.fromisoformat(ack["at"])
        if ack["until"] is not None:
            ack["until"] = datetime.fromisoformat(ack["until"])
    return ack


def _row(c: TestClient, key: str = KEY) -> dict[str, Any] | None:
    async def go() -> dict[str, Any] | None:
        async with _svc(c).storage.engine.connect() as conn:
            q = select(alert_state).where(alert_state.c.key == key)
            r = (await conn.execute(q)).mappings().first()
            return dict(r) if r else None

    return c.portal.call(go)


def _tick(c: TestClient, at: datetime) -> None:
    c.portal.call(_svc(c).alerts.tick, at)


def _beside(c: TestClient) -> list[Any]:
    """The engine's events, captured beside the notifier."""
    events: list[Any] = []

    async def capture(ev: Any) -> None:
        events.append(ev)

    _svc(c).alerts.listeners.append(capture)
    return events


def _mine(sent: list[dict[str, Any]]) -> list[str]:
    return [m["title"] for m in sent if m["tag"].startswith(f"{RULE}|")]


def _kinds(events: list[Any]) -> list[tuple[str, str, bool]]:
    return [(e.kind, e.severity, e.acknowledged) for e in events if e.rule.id == RULE]


# ---------------------------------------------------------------- acknowledging


def test_an_acknowledgement_until_it_clears_stops_reminders_for_everyone(
    c: TestClient, clock: list[datetime]
) -> None:
    events = _events(c)
    _add(c, repeat="1h")
    _temp(c, 31, T0)
    r = _ack(c)
    assert r.status_code == 200, r.text
    assert r.json()["acknowledged"]["by"] == OP
    for h in (1, 2, 5):
        _tick(c, T0 + timedelta(hours=h))
    assert _kinds(events) == [("fired", "warning", False)]
    assert _acked(c) == {"at": T0, "until": None, "by": OP}
    assert [(a["actor"], a["action"], a["target"], a["detail"]) for a in _audits(c, "alert.")] == [
        (OP, "alert.ack", KEY, {"for": None})
    ]

    clock[0] = T0 + timedelta(minutes=10)
    assert _ack(c, "1.5h", ADMIN).status_code == 200
    until = T0 + timedelta(minutes=100)
    assert _acked(c) == {"at": clock[0], "until": until, "by": ADMIN}
    assert _audits(c, "alert.")[-1]["detail"] == {"for": "90m"}


def test_by_is_shown_only_when_more_than_one_user_can_see_alerts(
    settings: Settings, clock: list[datetime]
) -> None:
    alone = site_config(
        auth={"users": [{"email": ADMIN, "roles": ["admin"]}]},
        alerts=_cfg().alerts.model_dump(by_alias=True, exclude_none=True),
    )
    with _stack(settings, alone) as c:
        _switch(c)
        _add(c)
        _temp(c, 31, T0)
        assert _ack(c, "1h", ADMIN).status_code == 200
        assert _acked(c) == {"at": T0, "until": T0 + timedelta(hours=1), "by": None}
        assert _audits(c, "alert.ack")[0]["actor"] == ADMIN
        # a second user added in Sensable counts (docs/specs/users-in-zbui.md)
        assert c.post("/api/v1/users/import", headers=H).status_code == 200
        r = c.post("/api/v1/users", json={"email": OP, "role": "viewer"}, headers=H)
        assert r.status_code == 201, r.text
        assert _acked(c)["by"] == ADMIN  # type: ignore[index]


def test_a_built_in_alert_can_be_acknowledged_and_keeps_it_through_a_severity_change(
    c: TestClient,
) -> None:
    events = _events(c)
    feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
    plug = _listed(c, "offline")["device_id"]
    assert _ack(c, None, rule="offline", dev=plug).status_code == 200
    r = c.patch(
        "/api/v1/alerts/settings", json={"offline": {"on": True, "severity": "critical"}}, headers=H
    )
    assert r.status_code == 200, r.text
    assert _listed(c, "offline")["severity"] == "critical"
    assert _acked(c, "offline") is not None
    assert [e.kind for e in events] == ["fired"]


# ---------------------------------------------------------------- while acknowledged


def test_escalations_below_critical_are_stored_not_pushed_and_critical_ends_it(
    c: TestClient,
) -> None:
    sent = _pushes(c)
    events = _beside(c)
    _add(c, repeat="1h")
    _temp(c, 31, T0)  # warning: pushed
    _temp(c, 26, T0 + timedelta(minutes=5))  # eased to info
    assert _ack(c).status_code == 200
    _temp(c, 31, T0 + timedelta(minutes=10))  # escalated to warning while acknowledged
    st = _svc(c).alerts.states[KEY]
    assert st.last_notified_at == T0
    assert _listed(c)["severity"] == "warning"
    assert _mine(sent) == ["Greenhouse heat"]
    _temp(c, 36, T0 + timedelta(minutes=20))  # to critical: notifies and ends it
    assert _mine(sent)[1:] == ["Greenhouse heat: now critical"]
    assert st.last_notified_at == T0 + timedelta(minutes=20)
    assert _acked(c) is None
    assert _kinds(events)[2:] == [
        ("escalated", "warning", True),
        ("escalated", "critical", True),
    ]
    stored = _row(c)
    assert stored is not None and stored["acked_at"] is None


def test_an_alert_acknowledged_at_critical_ends_it_when_it_climbs_back(c: TestClient) -> None:
    _add(c)
    _temp(c, 36, T0)
    assert _ack(c).status_code == 200
    _temp(c, 31, T0 + timedelta(minutes=1))  # eased to warning: still acknowledged
    assert _acked(c) is not None
    _temp(c, 36, T0 + timedelta(minutes=2))
    assert _acked(c) is None


def test_resolving_ends_it_and_the_next_breach_fires_unacknowledged(c: TestClient) -> None:
    events = _events(c)
    _add(c)
    _temp(c, 31, T0)
    assert _ack(c).status_code == 200
    _temp(c, 20, T0 + timedelta(minutes=1))
    assert _row(c) is not None and _row(c)["acked_at"] is None  # type: ignore[index]
    _temp(c, 31, T0 + timedelta(minutes=2))
    assert _acked(c) is None
    assert _kinds(events)[1:] == [("resolved", "warning", True), ("fired", "warning", False)]


# ---------------------------------------------------------------- when the time runs out


def test_when_the_time_runs_out_one_reminder_is_pushed_even_without_repeat(
    c: TestClient, clock: list[datetime]
) -> None:
    sent = _pushes(c)
    _add(c)  # no repeat
    _temp(c, 31, T0)
    assert _ack(c, "1h").status_code == 200
    _tick(c, T0 + timedelta(minutes=59))
    assert len(_mine(sent)) == 1
    clock[0] = T0 + timedelta(minutes=61)
    assert _acked(c) is None  # expired, before any tick
    assert _unack(c).status_code == 404
    _tick(c, T0 + timedelta(minutes=61))
    assert _mine(sent)[1:] == ["Still active: Greenhouse heat"]
    _tick(c, T0 + timedelta(hours=5))
    assert len(_mine(sent)) == 2
    stored = _row(c)
    assert stored is not None and stored["acked_at"] is None


def test_an_escalation_after_the_time_runs_out_replaces_the_reminder(
    c: TestClient, clock: list[datetime]
) -> None:
    sent = _pushes(c)
    _add(c)
    _temp(c, 26, T0)  # info: below the minimum severity, so not pushed
    assert _ack(c, "1h").status_code == 200
    clock[0] = T0 + timedelta(minutes=61)
    _temp(c, 31, T0 + timedelta(minutes=61))  # to warning, after the time ran out: pushed
    _tick(c, T0 + timedelta(minutes=62))
    assert _mine(sent) == ["Greenhouse heat: now warning"]
    assert _row(c)["acked_at"] is None  # type: ignore[index]


# ---------------------------------------------------------------- withdrawing


def test_withdrawing_restores_the_reminder_clock(c: TestClient) -> None:
    events = _events(c)
    _add(c, repeat="1h")
    _temp(c, 31, T0)
    assert _ack(c).status_code == 200
    _tick(c, T0 + timedelta(hours=2))
    r = _unack(c, ADMIN)
    assert r.status_code == 204, r.text
    assert _unack(c, ADMIN).status_code == 404
    assert _acked(c) is None
    _tick(c, T0 + timedelta(hours=2, minutes=1))
    assert [k for k, _, _ in _kinds(events)] == ["fired", "reminder"]
    assert [(a["actor"], a["action"]) for a in _audits(c, "alert.")] == [
        (OP, "alert.ack"),
        (ADMIN, "alert.unack"),
    ]


def test_both_routes_tell_open_pages(c: TestClient) -> None:
    _add(c)
    _temp(c, 31, T0)
    svc = _svc(c)

    async def go() -> list[dict[str, Any]]:
        async with svc.bus.subscribe() as q:
            assert await svc.alerts.acknowledge(RULE, GH, OP, None) is not None
            assert await svc.alerts.unacknowledge(RULE, GH, OP)
            return [q.get_nowait() for _ in range(q.qsize())]

    got = c.portal.call(go)
    assert got == [{"event": "alert-ack", "data": {"rule_id": RULE, "device_id": GH}}] * 2


# ---------------------------------------------------------------- what lasts


def test_an_acknowledgement_survives_a_restart(settings: Settings, clock: list[datetime]) -> None:
    with _stack(settings) as c:
        _switch(c)
        _add(c)
        _temp(c, 31, T0)
        assert _ack(c, "4h").status_code == 200
    with _stack(settings) as c:
        assert _acked(c) == {"at": T0, "until": T0 + timedelta(hours=4), "by": OP}


def test_a_rule_edit_keeps_it_while_the_alert_fires_and_ends_it_otherwise(
    c: TestClient,
) -> None:
    rule = _add(c)
    _temp(c, 31, T0)
    assert _ack(c).status_code == 200
    path = f"/api/v1/alert-rules/{RULE}"
    assert c.put(path, json=_body(rule, name="Greenhouse heat"), headers=H).status_code == 200
    assert _acked(c) is not None
    assert c.put(path, json=_body(rule, location="porch"), headers=H).status_code == 200
    assert c.put(path, json=_body(rule), headers=H).status_code == 200
    _temp(c, 31, T0 + timedelta(minutes=1))
    assert _acked(c) is None


def test_deleting_the_rule_ends_it(c: TestClient) -> None:
    _add(c)
    _temp(c, 31, T0)
    assert _ack(c).status_code == 200
    assert c.delete(f"/api/v1/alert-rules/{RULE}", headers=H).status_code == 204
    assert _row(c) is None
    assert _ack(c).status_code == 404


def test_a_pending_alert_is_not_acknowledged_and_cannot_be(c: TestClient) -> None:
    _add(c, hold="10m")
    _temp(c, 31, T0)
    assert _listed(c)["state"] == "pending"
    assert _acked(c) is None
    assert _ack(c).status_code == 404


# ---------------------------------------------------------------- refusals


@pytest.mark.parametrize("path", ["/api/v1/alerts/ack", "/api/v1/alerts/unack"])
def test_the_routes_need_the_csrf_header(c: TestClient, path: str) -> None:
    _add(c)
    _temp(c, 31, T0)
    body = {"rule_id": RULE, "device_id": GH, "for": None}
    if path.endswith("unack"):
        del body["for"]
    r = c.post(path, json=body, headers={"X-Test-User": "viewer@example.com"})
    assert r.status_code == 403
    assert r.json()["detail"] == "CSRF check failed"  # checked before the role
    assert c.post(path, json=body, headers={"X-Test-User": OP}).status_code == 403
    assert _acked(c) is None


@pytest.mark.parametrize("path", ["/api/v1/alerts/ack", "/api/v1/alerts/unack"])
def test_a_viewer_is_refused_before_the_body_is_read(c: TestClient, path: str) -> None:
    _add(c)
    _temp(c, 31, T0)
    if path.endswith("unack"):
        assert _ack(c).status_code == 200
    r = c.post(path, json={"bad": 1}, headers={**H, "X-Test-User": "viewer@example.com"})
    assert r.status_code == 403
    good = {"rule_id": RULE, "device_id": GH, "for": None}
    if path.endswith("unack"):
        del good["for"]
    r = c.post(path, json=good, headers={**H, "X-Test-User": "viewer@example.com"})
    assert r.status_code == 403
    assert [a["action"] for a in _audits(c, "alert.")] == (
        ["alert.ack"] if path.endswith("unack") else []
    )


@pytest.mark.parametrize(
    "body",
    [
        {"rule_id": RULE, "device_id": GH, "for": None, "extra": 1},
        {"device_id": GH, "for": None},
        {"rule_id": RULE, "for": None},
        {"rule_id": 7, "device_id": GH, "for": None},
        {"rule_id": "r" * 129, "device_id": GH, "for": None},
        {"rule_id": RULE, "device_id": GH},
        {"rule_id": RULE, "device_id": GH, "for": "30s"},
        {"rule_id": RULE, "device_id": GH, "for": "366d"},
        {"rule_id": RULE, "device_id": GH, "for": "0s"},
        {"rule_id": RULE, "device_id": GH, "for": "soon"},
        {"rule_id": "nope", "device_id": GH, "for": "5s"},  # 422 before 404
    ],
)
def test_a_bad_ack_body_is_422(c: TestClient, body: dict[str, Any]) -> None:
    _add(c)
    _temp(c, 31, T0)
    r = c.post("/api/v1/alerts/ack", json=body, headers={**H, "X-Test-User": OP})
    assert r.status_code == 422, r.text
    assert _acked(c) is None
    assert _audits(c, "alert.") == []


@pytest.mark.parametrize(
    "body",
    [
        {"rule_id": RULE, "device_id": GH, "for": None},
        {"rule_id": RULE},
        {"rule_id": RULE, "device_id": 7},
    ],
)
def test_a_bad_unack_body_is_422(c: TestClient, body: dict[str, Any]) -> None:
    _add(c)
    _temp(c, 31, T0)
    assert _ack(c).status_code == 200
    r = c.post("/api/v1/alerts/unack", json=body, headers={**H, "X-Test-User": OP})
    assert r.status_code == 422, r.text
    assert _acked(c) is not None


def test_no_alert_or_no_acknowledgement_is_404(c: TestClient) -> None:
    _add(c)
    assert _ack(c).status_code == 404
    assert _ack(c, rule="nope").status_code == 404
    _temp(c, 31, T0)
    assert _unack(c).status_code == 404
    assert _audits(c, "alert.") == []


# ---------------------------------------------------------------- interleavings


def _gate(c: TestClient) -> tuple[asyncio.Event, asyncio.Event]:
    """Hold the next storage save of alert state until ``release`` is set; ``entered`` is set
    once it is held."""
    svc = _svc(c)
    real = svc.storage.save_alert_state
    entered, release = asyncio.Event(), asyncio.Event()
    first = [True]

    async def gated(row: dict[str, Any], audit: Any = None) -> None:
        if first[0]:
            first[0] = False
            entered.set()
            await release.wait()
        await real(row, audit)

    svc.storage.save_alert_state = gated
    return entered, release


def test_two_saves_committed_out_of_order_leave_the_row_as_memory_is(c: TestClient) -> None:
    _add(c)
    _temp(c, 31, T0)
    engine = _svc(c).alerts
    st = engine.states[KEY]

    async def go() -> None:
        entered, release = _gate(c)
        st.value = 1.0
        first = asyncio.create_task(engine.save_state(st))
        await entered.wait()
        st.value = 2.0
        second = asyncio.create_task(engine.save_state(st))
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.gather(first, second)

    c.portal.call(go)
    stored = _row(c)
    assert stored is not None and stored["value"] == 2.0


def test_a_save_queued_before_its_alert_is_removed_writes_no_row(c: TestClient) -> None:
    _add(c)
    _temp(c, 31, T0)
    _temp(c, 20, T0 + timedelta(minutes=1))  # resolved: ok, and kept in memory
    feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
    svc = _svc(c)
    engine = svc.alerts
    st = engine.states[KEY]
    other = next(s for s in engine.states.values() if s.rule_id == "offline")

    async def go() -> None:
        entered, release = _gate(c)
        holder = asyncio.create_task(engine.save_state(other))
        await entered.wait()
        queued = asyncio.create_task(engine.save_state(st))
        delete = asyncio.create_task(svc.alert_admin.delete_rule(ADMIN, RULE))
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.gather(holder, queued, delete)

    c.portal.call(go)
    assert KEY not in engine.states
    assert _row(c) is None


@pytest.mark.parametrize(("reading", "kind"), [(20, "resolved"), (36, "escalated")])
def test_an_alert_that_changes_while_it_is_acknowledged_ends_unacknowledged(
    c: TestClient, reading: float, kind: str
) -> None:
    events = _events(c)
    _add(c)
    _temp(c, 31, T0)
    svc = _svc(c)
    payload = f'{{"temperature": {reading}}}'.encode()

    async def go() -> Any:
        entered, release = _gate(c)
        ack = asyncio.create_task(svc.alerts.acknowledge(RULE, GH, OP, None))
        await entered.wait()
        change = asyncio.create_task(
            svc.transports.handle(f"{T}/greenhouse_th", payload, T0 + timedelta(minutes=1))
        )
        await asyncio.sleep(0.05)
        release.set()
        got, _ = await asyncio.gather(ack, change)
        return got

    answered = c.portal.call(go)
    assert answered is not None and answered["acknowledged"] is not None
    assert _kinds(events)[-1][:2] == (kind, "warning" if kind == "resolved" else "critical")
    assert svc.alerts.states[KEY].acked_at is None
    stored = _row(c)
    assert stored is not None and stored["acked_at"] is None
    assert [a["action"] for a in _audits(c, "alert.")] == ["alert.ack"]
