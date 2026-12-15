# SPDX-License-Identifier: Apache-2.0
"""The alert for a device that does not follow its automation
(docs/specs/automation-not-followed.md)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from sensable.alert_config import AlertSettings
from sensable.config import Settings
from sensable.push import render
from sensable.storage.repo import utcnow
from sensable.storage.tables import audit_log, kv

from .conftest import site_config
from .test_automations import (
    ADMIN,
    AUTO,
    OP,
    OUTPUT,
    PLUG,
    SET,
    TH,
    VIEWER,
    Rig,
    catalog,
    ends_quickly,
    rule,
    settle,
    started,
)
from .test_commands import describe
from .transports import ID, listed

RULE = "automation-not-followed"
SETTINGS = "/api/v1/alerts/settings"
NOT_FOLLOWED = {"on": True, "severity": "warning", "after": "2m"}
HELD = rule(hold=600)  # below 55 °F for ten minutes: heater on


def switch(rig: Rig) -> None:
    """Alerts managed in Sensable, firing after two minutes."""
    assert rig.c.post("/api/v1/alerts/import", headers=ADMIN).status_code == 200
    set_to(rig)


def set_to(rig: Rig, **not_followed: Any) -> None:
    body = {**NOT_FOLLOWED, **not_followed}
    r = rig.c.patch(SETTINGS, json={"not_followed": body}, headers=ADMIN)
    assert r.status_code == 200, r.text


def capture(rig: Rig) -> list[Any]:
    events: list[Any] = []

    async def keep(ev: Any) -> None:
        events.append(ev)

    rig.svc.alerts.listeners = [keep]
    return events


def seen(events: list[Any]) -> list[tuple[str, str]]:
    return [(e.device.id, e.kind) for e in events if e.rule.id == RULE]


def firing(rig: Rig) -> list[dict[str, Any]]:
    return [a for a in rig.c.get("/api/v1/alerts", headers=ADMIN).json() if a["rule_id"] == RULE]


def tried(rig: Rig, t0: datetime, *rules: dict[str, Any]) -> None:
    """The plug asked for on at ``t0``, and not following."""
    ends_quickly(rig)
    rig.rules(*(rules or (rule(),)))
    rig.report(TH, {"temperature": 10.0}, t0)
    assert rig.sets() == ["ON"]
    settle(rig)


def waits(rig: Rig, t0: datetime, *minutes: int) -> None:
    """Ticks at each of ``minutes`` after ``t0``, letting each try's command end."""
    for m in minutes:
        rig.tick(t0 + timedelta(minutes=m))
        settle(rig)


def fired(rig: Rig, t0: datetime) -> list[Any]:
    """Tries at 0, 1 and 3 minutes; the third finds the second's wait run out past `after`."""
    events = capture(rig)
    tried(rig, t0)
    waits(rig, t0, 1, 3)
    assert seen(events) == [(PLUG, "fired")]
    return events


@pytest.fixture
def rig(settings: Settings) -> Iterator[Rig]:
    with started(settings) as r:
        r.report(PLUG, {"state": "OFF"})
        switch(r)
        yield r


# ---------------------------------------------------------------- criterion 1: the rule


def test_a_file_rule_may_not_take_the_id() -> None:
    cold = {"id": RULE, "name": "Cold", "property": "temperature", "below": 4}
    with pytest.raises(ValidationError, match="reserved for the built-in rules"):
        site_config(alerts={"rules": [cold]})


def test_a_rule_added_in_sensable_is_never_given_the_id(rig: Rig) -> None:
    body = {
        "name": "Automation not followed",
        "device": None,
        "location": "greenhouse",
        "property": "temperature",
        "direction": "above",
        "levels": {
            "info": {"on": True, "value": 25},
            "warning": {"on": False, "value": None},
            "critical": {"on": False, "value": None},
        },
        "hysteresis": 1,
        "hold": "0s",
        "repeat": None,
    }
    r = rig.c.post("/api/v1/alert-rules", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    assert r.json()["id"] != RULE


def test_it_reminds_on_the_default_repeat(rig: Rig) -> None:
    rig.c.patch(SETTINGS, json={"repeat": "1h"}, headers=ADMIN)
    t0 = utcnow()
    events = fired(rig, t0)
    rig.c.portal.call(rig.svc.alerts.tick, t0 + timedelta(minutes=62))
    assert seen(events)[1:] == []
    rig.c.portal.call(rig.svc.alerts.tick, t0 + timedelta(minutes=64))
    assert seen(events)[1:] == [(PLUG, "reminder")]


def test_it_reminds_when_an_acknowledgement_runs_out(rig: Rig) -> None:
    rig.c.patch(SETTINGS, json={"repeat": None}, headers=ADMIN)
    t0 = utcnow()
    events = fired(rig, t0)
    ack = {"rule_id": RULE, "device_id": PLUG, "for": "5m"}  # runs out after the firing
    assert rig.c.post("/api/v1/alerts/ack", json=ack, headers=OP).status_code == 200
    rig.c.portal.call(rig.svc.alerts.tick, utcnow() + timedelta(minutes=6))
    assert seen(events)[1:] == [(PLUG, "reminder")]


def test_alert_rules_lists_it(rig: Rig) -> None:
    ids = [r["id"] for r in rig.c.get("/api/v1/alert-rules", headers=VIEWER).json()]
    assert RULE in ids


# ---------------------------------------------------------------- criterion 2: settings


def stored(rig: Rig, key: str) -> Any:
    async def go() -> Any:
        async with rig.svc.storage.engine.connect() as conn:
            row = (await conn.execute(select(kv.c.value).where(kv.c.key == key))).first()
            return None if row is None else row[0]

    return rig.c.portal.call(go)


def settings_audits(rig: Rig) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with rig.svc.storage.engine.connect() as conn:
            rows = await conn.execute(select(audit_log).order_by(audit_log.c.id))
            return [dict(r) for r in rows.mappings() if r["action"] == "alerts.settings"]

    return rig.c.portal.call(go)


def test_the_defaults_hold_with_no_row_and_the_switch_writes_none(settings: Settings) -> None:
    with started(settings) as rig:
        assert rig.c.post("/api/v1/alerts/import", headers=ADMIN).status_code == 200
        assert stored(rig, "alerts.not_followed") is None
        body = rig.c.get(SETTINGS, headers=ADMIN).json()
        assert body["not_followed"] == {"on": True, "severity": "warning", "after": "10m"}


def test_a_patch_stores_the_row_audits_once_and_leaves_alerts_settings(
    settings: Settings,
) -> None:
    with started(settings) as rig:
        assert rig.c.post("/api/v1/alerts/import", headers=ADMIN).status_code == 200
        want = {"on": False, "severity": "critical", "after": "30m"}
        r = rig.c.patch(SETTINGS, json={"not_followed": want}, headers=ADMIN)
        assert r.status_code == 200, r.text
        assert r.json()["not_followed"] == want
        assert rig.c.get(SETTINGS, headers=ADMIN).json()["not_followed"] == want
        assert stored(rig, "alerts.not_followed") == want
        assert "not_followed" not in stored(rig, "alerts.settings")
        rows = settings_audits(rig)
        assert [sorted(r["detail"]) for r in rows] == [["not_followed"]]
        rig.c.patch(SETTINGS, json={"not_followed": want}, headers=ADMIN)
        assert len(settings_audits(rig)) == 1  # unchanged: nothing written
        both = {"repeat": "2h", "not_followed": {**want, "after": "20m"}}
        assert rig.c.patch(SETTINGS, json=both, headers=ADMIN).status_code == 200
        rows = settings_audits(rig)
        assert [sorted(r["detail"]) for r in rows[1:]] == [["not_followed", "repeat"]]


def test_the_stored_settings_still_validate_as_they_are(settings: Settings) -> None:
    with started(settings) as rig:
        assert rig.c.post("/api/v1/alerts/import", headers=ADMIN).status_code == 200
        want = {"on": False, "severity": "critical", "after": "30m"}
        rig.c.patch(SETTINGS, json={"not_followed": want}, headers=ADMIN)
        AlertSettings.model_validate(stored(rig, "alerts.settings"))


def test_before_the_switch_a_patch_is_refused(settings: Settings) -> None:
    with started(settings) as rig:
        r = rig.c.patch(SETTINGS, json={"not_followed": NOT_FOLLOWED}, headers=ADMIN)
        assert r.status_code == 409, r.text
        body = rig.c.get(SETTINGS, headers=ADMIN).json()
        assert body["not_followed"] == {"on": True, "severity": "warning", "after": "10m"}


@pytest.mark.parametrize(
    "value",
    [
        {**NOT_FOLLOWED, "after": "30s"},
        {**NOT_FOLLOWED, "after": "366d"},
        {**NOT_FOLLOWED, "count": 3},
        {**NOT_FOLLOWED, "on": "yes"},
        {**NOT_FOLLOWED, "severity": "loud"},
        {"on": True, "severity": "warning"},
        None,
    ],
)
def test_bad_settings_are_refused(rig: Rig, value: Any) -> None:
    r = rig.c.patch(SETTINGS, json={"not_followed": value}, headers=ADMIN)
    assert r.status_code == 422, r.text


def test_only_an_admin_changes_them(rig: Rig) -> None:
    r = rig.c.patch(SETTINGS, json={"not_followed": NOT_FOLLOWED}, headers=VIEWER)
    assert r.status_code == 403


# ---------------------------------------------------------------- criterion 4: fire


def test_it_fires_at_the_first_wait_run_out_past_after(rig: Rig) -> None:
    events = capture(rig)
    t0 = utcnow()
    tried(rig, t0)
    waits(rig, t0, 1)  # the first try's wait: one minute is not yet two
    assert seen(events) == []
    rig.tick(t0 + timedelta(minutes=2, seconds=30))  # past `after`, inside the second's wait
    assert seen(events) == []
    waits(rig, t0, 3)
    assert seen(events) == [(PLUG, "fired")]
    assert [(e.rule.property, e.severity) for e in events] == [("state", "warning")]
    waits(rig, t0, 7)
    assert seen(events) == [(PLUG, "fired")]
    assert [a["device_id"] for a in firing(rig)] == [PLUG]


def test_a_failed_publish_counts(rig: Rig) -> None:
    events = capture(rig)
    rig.mqtt.fail = RuntimeError("broker gone")
    t0 = utcnow()
    ends_quickly(rig)
    rig.rules(rule())
    rig.report(TH, {"temperature": 10.0}, t0)
    waits(rig, t0, 1, 3)
    assert seen(events) == [(PLUG, "fired")]


def test_off_for_the_site_nothing_fires(rig: Rig) -> None:
    set_to(rig, on=False)
    events = capture(rig)
    t0 = utcnow()
    tried(rig, t0)
    waits(rig, t0, 1, 3, 7)
    assert seen(events) == []


@pytest.mark.parametrize("how", ["device off", "override off"])
def test_off_for_the_device_nothing_fires(rig: Rig, how: str) -> None:
    rig.rules(rule())
    if how == "device off":
        r = rig.c.patch(f"/api/v1/devices/{PLUG}/alerts", json={"off": True}, headers=ADMIN)
    else:
        r = rig.c.put(f"/api/v1/devices/{PLUG}/alerts/{RULE}", json={"on": False}, headers=ADMIN)
    assert r.status_code == 200, r.text
    events = capture(rig)
    t0 = utcnow()
    tried(rig, t0)
    waits(rig, t0, 1, 3, 7)
    assert seen(events) == []


def test_the_engine_fires_nothing_for_a_hidden_device(rig: Rig) -> None:
    assert rig.c.post("/api/v1/device-settings/import", headers=ADMIN).status_code == 200
    hide = {"hidden": True}
    assert rig.c.patch(f"/api/v1/devices/{PLUG}/settings", json=hide, headers=ADMIN).is_success
    events = capture(rig)
    t0 = utcnow()
    dev = rig.svc.registry.by_id[PLUG]
    rig.c.portal.call(rig.svc.alerts.on_try_ended, dev, "state", t0, t0 + timedelta(minutes=5))
    assert seen(events) == []


def test_a_hidden_device_fires_nothing(rig: Rig) -> None:
    assert rig.c.post("/api/v1/device-settings/import", headers=ADMIN).status_code == 200
    events = capture(rig)
    t0 = utcnow()
    tried(rig, t0)
    hide = {"hidden": True}
    assert rig.c.patch(f"/api/v1/devices/{PLUG}/settings", json=hide, headers=ADMIN).is_success
    waits(rig, t0, 1, 3, 7)
    assert seen(events) == []


def test_an_unplaced_device_fires_nothing(rig: Rig) -> None:
    assert rig.c.post("/api/v1/locations/import", headers=ADMIN).status_code == 200
    r = rig.c.put(f"/api/v1/devices/{PLUG}/location", json={"location": None}, headers=ADMIN)
    assert r.status_code == 200, r.text
    events = capture(rig)
    t0 = utcnow()
    tried(rig, t0)
    waits(rig, t0, 1, 3, 7)
    assert seen(events) == []


def test_a_removed_device_fires_nothing(rig: Rig) -> None:
    events = capture(rig)
    t0 = utcnow()
    tried(rig, t0)
    listed(rig.c, [i for i in ID.values() if i != PLUG])
    dev = rig.svc.registry.by_id[PLUG]
    assert dev.removed
    rig.c.portal.call(rig.svc.alerts.on_try_ended, dev, "state", t0, t0 + timedelta(minutes=5))
    assert seen(events) == []


# ---------------------------------------------------------------- criterion 5: back from quiet


def test_a_device_back_from_quiet_is_tried_afresh_before_it_fires(rig: Rig) -> None:
    events = capture(rig)
    t0 = utcnow()
    tried(rig, t0)
    rig.avail(PLUG, "offline", t0 + timedelta(seconds=5))
    waits(rig, t0, 1, 3, 7)  # quiet: no try, so no wait has run out
    assert seen(events) == [] and len(rig.sets()) == 1
    rig.avail(PLUG, "online", t0 + timedelta(minutes=8))
    rig.report(PLUG, {"state": "OFF"}, t0 + timedelta(minutes=8, seconds=1))
    assert len(rig.sets()) == 2  # the fresh try, at once
    settle(rig)
    assert seen(events) == []
    rig.tick(t0 + timedelta(minutes=8, seconds=50))
    assert seen(events) == []
    waits(rig, t0, 10)  # its wait has run out
    assert seen(events) == [(PLUG, "fired")]


# ---------------------------------------------------------------- criterion 6: resolve


def test_the_device_following_resolves_it(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    rig.report(PLUG, {"state": "ON"}, t0 + timedelta(minutes=4))
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]
    assert firing(rig) == []


def test_the_output_wanting_nothing_resolves_it(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    rig.report(TH, {"temperature": 15.0}, t0 + timedelta(minutes=4))  # warm: idle
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_a_pause_resolves_it(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    rig.svc.registry.by_id[PLUG].state["state"] = "ON"  # held quietly: no report
    rig.report(PLUG, {"state": "OFF"}, t0 + timedelta(minutes=4))  # by hand: a pause
    assert rig.output()["status"]["reason"] == "paused"
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_control_off_resolves_it(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    assert rig.c.post("/api/v1/features/import", headers=ADMIN).status_code == 200
    r = rig.c.patch("/api/v1/features", json={"control": False}, headers=ADMIN)
    assert r.status_code == 200, r.text
    rig.tick(t0 + timedelta(minutes=4))
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_the_device_removed_resolves_it(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    listed(rig.c, [i for i in ID.values() if i != PLUG])
    rig.tick(t0 + timedelta(minutes=4))
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_deleting_the_output_resolves_it(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    assert rig.c.delete(OUTPUT, headers=ADMIN).status_code == 204
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


L2 = f"{AUTO}/state_l2"


def test_a_second_output_not_following_keeps_it_firing(rig: Rig) -> None:
    entries = catalog()
    plug = next(d for d in entries if d["id"] == PLUG)
    plug["specs"]["state_l2"] = {
        "type": "binary",
        "access": 7,
        "value_on": "ON",
        "value_off": "OFF",
    }
    describe(rig.c, entries)
    t0 = utcnow()
    rig.report(PLUG, {"state_l2": "OFF"}, t0 - timedelta(seconds=1))
    body = {"winner": "off", "fallback": "on", "rules": [rule()], "events": []}
    assert rig.c.put(L2, json=body, headers=ADMIN).status_code == 200
    events = capture(rig)
    ends_quickly(rig)
    rig.rules(rule())
    rig.report(TH, {"temperature": 10.0}, t0)  # both outputs tried
    assert sorted(map(str, (p for t, p in rig.mqtt.sent if t == SET))) == [
        "{'state': 'ON'}",
        "{'state_l2': 'ON'}",
    ]
    settle(rig)
    waits(rig, t0, 1, 3)
    assert seen(events) == [(PLUG, "fired")]
    rig.report(PLUG, {"state": "ON"}, t0 + timedelta(minutes=4))  # one output follows
    assert seen(events) == [(PLUG, "fired")]
    waits(rig, t0, 7)  # the lock's own wait runs out
    assert seen(events) == [(PLUG, "fired")]
    rig.report(PLUG, {"state_l2": "ON"}, t0 + timedelta(minutes=8))
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_a_change_to_another_value_not_held_resolves_nothing(rig: Rig) -> None:
    t0 = utcnow()
    events = capture(rig)
    tried(rig, t0, rule(), rule(op="above", value=25.0, to="off"))
    waits(rig, t0, 1, 3)
    assert seen(events) == [(PLUG, "fired")]
    rig.svc.registry.by_id[PLUG].state["state"] = "ON"  # held quietly: no report
    rig.report(TH, {"temperature": 30.0}, t0 + timedelta(minutes=4))  # hot: off, not held
    assert rig.output()["status"]["value"] == "off"
    assert seen(events) == [(PLUG, "fired")]


# ---------------------------------------------------------------- criterion 7: gates


def test_hiding_the_device_ends_it(rig: Rig) -> None:
    assert rig.c.post("/api/v1/device-settings/import", headers=ADMIN).status_code == 200
    t0 = utcnow()
    events = fired(rig, t0)
    hide = {"hidden": True}
    assert rig.c.patch(f"/api/v1/devices/{PLUG}/settings", json=hide, headers=ADMIN).is_success
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_unplacing_the_device_ends_it_silently(rig: Rig) -> None:
    assert rig.c.post("/api/v1/locations/import", headers=ADMIN).status_code == 200
    t0 = utcnow()
    events = fired(rig, t0)
    r = rig.c.put(f"/api/v1/devices/{PLUG}/location", json={"location": None}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert seen(events) == [(PLUG, "fired")]
    assert firing(rig) == []


def test_turning_it_off_ends_it_and_back_on_fires_at_the_next_wait(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    set_to(rig, on=False)
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]
    set_to(rig, on=True)
    assert seen(events)[2:] == []
    waits(rig, t0, 7)
    assert seen(events)[2:] == [(PLUG, "fired")]


@pytest.mark.parametrize("how", ["device off", "override off"])
def test_turning_it_off_for_the_device_ends_it(rig: Rig, how: str) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    if how == "device off":
        r = rig.c.patch(f"/api/v1/devices/{PLUG}/alerts", json={"off": True}, headers=ADMIN)
    else:
        r = rig.c.put(f"/api/v1/devices/{PLUG}/alerts/{RULE}", json={"on": False}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert seen(events) == [(PLUG, "fired"), (PLUG, "resolved")]


def test_a_new_severity_moves_a_firing_alert_without_an_event(rig: Rig) -> None:
    t0 = utcnow()
    events = fired(rig, t0)
    set_to(rig, severity="critical")
    assert [a["severity"] for a in firing(rig)] == ["critical"]
    body = {"on": True, "severity": "info"}
    r = rig.c.put(f"/api/v1/devices/{PLUG}/alerts/{RULE}", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert [a["severity"] for a in firing(rig)] == ["info"]
    assert seen(events) == [(PLUG, "fired")]


# ---------------------------------------------------------------- criterion 8: restart


def stored_events(rig: Rig) -> list[Any]:
    items = rig.c.get("/api/v1/alert-events?limit=100", headers=ADMIN).json()["items"]
    return [e for e in items if e["rule_id"] == RULE]


def test_a_restart_keeps_it_firing_and_acknowledged(settings: Settings) -> None:
    t0 = utcnow()
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        switch(rig)
        fired(rig, t0)
        ack = {"rule_id": RULE, "device_id": PLUG, "for": None}
        assert rig.c.post("/api/v1/alerts/ack", json=ack, headers=OP).status_code == 200
        before = stored_events(rig)
    with started(settings) as rig:
        [alert] = firing(rig)
        assert alert["acknowledged"] is not None
        assert stored_events(rig) == before
        events = capture(rig)
        rig.tick(utcnow())
        assert seen(events) == [] and firing(rig) != []
        rig.report(PLUG, {"state": "ON"})
        assert seen(events) == [(PLUG, "resolved")]


def test_a_restart_with_a_hold_starting_over_keeps_it_firing(settings: Settings) -> None:
    t0 = utcnow() - timedelta(minutes=10)
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        switch(rig)
        events = capture(rig)
        ends_quickly(rig)
        rig.rules(HELD)
        rig.report(TH, {"temperature": 10.0}, t0)
        rig.report(TH, {"temperature": 10.0}, t0 + timedelta(minutes=10))  # held: on
        settle(rig)
        waits(rig, t0, 11, 13)
        assert seen(events) == [(PLUG, "fired")]
        before = stored_events(rig)
    with started(settings) as rig:
        events = capture(rig)
        rig.tick(utcnow())
        assert rig.output()["status"]["reason"] == "idle"  # the hold starts over
        assert seen(events) == [] and firing(rig) != []
        assert stored_events(rig) == before
        rig.report(TH, {"temperature": 15.0})  # the condition ends
        assert seen(events) == [(PLUG, "resolved")]


# ---------------------------------------------------------------- criterion 9: push


def test_the_push_text(rig: Rig) -> None:
    rig.c.patch(SETTINGS, json={"repeat": "1h"}, headers=ADMIN)
    t0 = utcnow()
    events = fired(rig, t0)
    rig.c.portal.call(rig.svc.alerts.tick, t0 + timedelta(minutes=64))
    rig.report(PLUG, {"state": "ON"}, t0 + timedelta(minutes=65))
    where = f"{events[0].label} ({events[0].location})"
    assert events[0].location is not None
    assert [render(e, "celsius")["body"] for e in events if e.rule.id == RULE] == [
        f"{where}: state has not followed its automation",
        f"{where} has still not followed its automation",
        f"{where}: no automation is waiting on it now",
    ]


# ---------------------------------------------------------------- criterion 10: per device


def device_rules(rig: Rig, dev: str) -> list[dict[str, Any]]:
    r = rig.c.get(f"/api/v1/devices/{dev}/alerts", headers=ADMIN)
    assert r.status_code == 200, r.text
    out: list[dict[str, Any]] = r.json()["rules"]
    return out


def test_it_is_listed_only_for_an_outputs_device(rig: Rig) -> None:
    rig.rules(rule())
    ids = [x["id"] for x in device_rules(rig, PLUG)]
    assert ids[ids.index("firmware-update") + 1] == RULE
    entry = next(x for x in device_rules(rig, PLUG) if x["id"] == RULE)
    assert entry["kind"] == "automation"
    assert RULE not in [x["id"] for x in device_rules(rig, TH)]


def test_an_override_on_another_device_is_refused(rig: Rig) -> None:
    r = rig.c.put(f"/api/v1/devices/{TH}/alerts/{RULE}", json={"on": False}, headers=ADMIN)
    assert r.status_code == 409, r.text
    assert "not the output of an automation" in r.text


@pytest.mark.parametrize(
    "body",
    [
        {"on": True, "percent": 20},
        {"on": True, "levels": {"info": {"on": True, "value": 1}}},
    ],
)
def test_an_override_takes_only_on_and_severity(rig: Rig, body: dict[str, Any]) -> None:
    rig.rules(rule())
    r = rig.c.put(f"/api/v1/devices/{PLUG}/alerts/{RULE}", json=body, headers=ADMIN)
    assert r.status_code == 422, r.text


def test_an_override_sets_the_severity(rig: Rig) -> None:
    rig.rules(rule())
    body = {"on": True, "severity": "critical"}
    r = rig.c.put(f"/api/v1/devices/{PLUG}/alerts/{RULE}", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    events = fired(rig, utcnow())
    assert events[0].severity == "critical"
