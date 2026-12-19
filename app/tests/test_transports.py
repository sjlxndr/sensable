# SPDX-License-Identifier: Apache-2.0
"""The transport contract, through the throwaway transports (docs/specs/transports.md, Phase 2a:
criteria 11, 12, 13, 17 and 36)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from sensable.api.app import create_app
from sensable.config import Settings

from .conftest import HeaderVerifier, site_config
from .transports import (
    BENCH,
    BENCH_OTHER,
    FakeClient,
    available,
    failed,
    listed,
    report,
    seen,
    send,
)

H = {"X-Requested-With": "sensable"}
ADMIN = {**H, "X-Test-User": "admin@example.com"}
OP = {**H, "X-Test-User": "op@example.com"}
TEMP = {"type": "numeric", "access": 1, "unit": "°C"}
LEVEL = {"type": "numeric", "access": 3, "category": "config", "value_min": 0, "value_max": 100}
SWITCH = {"type": "binary", "access": 3, "value_on": "ON", "value_off": "OFF"}


@contextmanager
def started(
    settings: Settings, *enabled: str, features: dict[str, bool] | None = None
) -> Iterator[TestClient]:
    s = settings.model_copy(update={"transports": list(enabled or ("bench", "bench_other"))})
    app = create_app(
        s,
        site_config(features=features or {"control": True, "pairing": True}),
        verifier=HeaderVerifier(),
        background=False,
        transports=[BENCH, BENCH_OTHER],
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


@pytest.fixture
def c(settings: Settings) -> Iterator[TestClient]:
    with started(settings) as client:
        yield client


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def device(c: TestClient, device_id: str) -> dict[str, Any]:
    r = c.get(f"/api/v1/devices/{device_id}")
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def dropped(transport: str, reason: str) -> float:
    v = REGISTRY.get_sample_value(
        "sensable_transport_dropped_total", {"transport": transport, "reason": reason}
    )
    return v or 0.0


def mqtt(c: TestClient, kind: str = "bench") -> FakeClient:
    client = FakeClient()
    svc(c).transports.connection(kind).client = client
    return client


# ---------------------------------------------------------------- criterion 11: the events


def test_a_seen_device_is_listed_and_owned_by_its_transport(c: TestClient) -> None:
    seen(c, "bench:a1", "porch_th", specs={"temperature": TEMP}, model="TH-1")
    d = device(c, "bench:a1")
    assert d["friendly_name"] == "porch_th" and d["model"] == "TH-1"
    assert d["in_catalog"] is True and d["transport"] == "bench"


def test_a_report_updates_state_and_readings(c: TestClient) -> None:
    seen(c, "bench:a1", specs={"temperature": TEMP})
    report(c, "bench:a1", {"temperature": 21.5})
    d = device(c, "bench:a1")
    assert d["state"]["temperature"] == 21.5 and d["last_seen"] is not None
    r = c.get("/api/v1/devices/bench:a1/messages", headers=ADMIN)
    assert [m["payload"] for m in r.json()["items"]] == [{"temperature": 21.5}]


def test_an_availability_change_reaches_the_device(c: TestClient) -> None:
    seen(c, "bench:a1")
    available(c, "bench:a1", "offline")
    assert device(c, "bench:a1")["availability"] == "offline"


def test_the_retain_flag_reaches_parse_and_defaults_to_false(c: TestClient) -> None:
    # docs/specs/transports.md, the contract's `parse` (phase 3a).
    bench = svc(c).transports.running("bench")
    send(c, "bench/ignored", {}, retained=True)
    send(c, "bench/ignored", {})
    assert bench.parsed[-2:] == [("bench/ignored", True), ("bench/ignored", False)]


def test_a_device_whose_first_event_is_availability_is_stored(settings: Settings) -> None:
    # docs/specs/transports.md, Phase 3: Storage.set_availability creates the missing row
    # (criterion 46, through the throwaway transport).
    with started(settings) as c:
        available(c, "spare:b9", "offline")
        rows = {r["id"]: r for r in c.portal.call(svc(c).storage.list_devices)}
        assert rows["spare:b9"]["availability"] == "offline"
        assert rows["spare:b9"]["friendly_name"] == "b9"
        assert rows["spare:b9"]["transport"] == "bench_other"
    with started(settings) as c:
        d = device(c, "spare:b9")
        assert d["in_catalog"] is True and d["availability"] == "offline"


def test_a_report_for_an_unknown_device_creates_it_first(c: TestClient) -> None:
    report(c, "spare:b1", {"temperature": 3.0}, name="shed")
    d = device(c, "spare:b1")
    assert d["friendly_name"] == "shed" and d["state"] == {"temperature": 3.0}
    assert d["transport"] == "bench_other"


def test_without_a_complete_list_any_event_lists_the_device(c: TestClient) -> None:
    available(c, "spare:b1")
    assert device(c, "spare:b1")["in_catalog"] is True


def test_with_a_complete_list_only_seen_lists_a_device(c: TestClient) -> None:
    report(c, "bench:a9", {"temperature": 3.0})
    reg = svc(c).registry
    assert reg.get("bench:a9").in_catalog is False and reg.get("bench:a9").removed
    seen(c, "bench:a9")
    assert reg.get("bench:a9").in_catalog is True


def test_a_provisional_device_is_neither_listed_nor_removed(c: TestClient) -> None:
    report(c, "bench:tmp-1", {"temperature": 3.0}, name="shed")
    d = device(c, "bench:tmp-1")
    assert d["in_catalog"] is False and not svc(c).registry.get("bench:tmp-1").removed
    seen(c, "bench:tmp-1")
    assert svc(c).registry.get("bench:tmp-1").in_catalog is False


def test_a_device_list_unlists_only_the_transports_own_missing_devices(c: TestClient) -> None:
    for d in ("bench:a1", "bench:a2"):
        seen(c, d)
    seen(c, "spare:b1")
    report(c, "bench:tmp-1", {"temperature": 1.0})
    listed(c, ["bench:a1"])
    reg = svc(c).registry
    assert reg.get("bench:a1").in_catalog and not reg.get("bench:a2").in_catalog
    assert reg.get("bench:a2").removed
    assert reg.get("spare:b1").in_catalog
    assert not reg.get("bench:tmp-1").removed


def test_a_seen_device_takes_over_the_provisional_one_it_replaces(c: TestClient) -> None:
    report(c, "bench:tmp-1", {"temperature": 7.0}, name="shed")
    seen(c, "bench:a1", "shed", replaces="bench:tmp-1")
    reg = svc(c).registry
    assert reg.get("bench:tmp-1") is None
    assert reg.get("bench:a1").state == {"temperature": 7.0}
    stored = {r["id"] for r in c.portal.call(svc(c).storage.list_devices)}
    assert "bench:tmp-1" not in stored and "bench:a1" in stored
    r = c.get("/api/v1/devices/bench:a1/messages", headers=ADMIN)
    assert [m["payload"] for m in r.json()["items"]] == [{"temperature": 7.0}]


def test_the_device_belongs_to_the_transport_that_last_sent_an_event_for_it(
    c: TestClient,
) -> None:
    seen(c, "shared:x1", transport="bench")
    assert device(c, "shared:x1")["transport"] == "bench"
    report(c, "shared:x1", {"temperature": 2.0}, transport="bench_other")
    assert device(c, "shared:x1")["transport"] == "bench_other"
    rows = {r["id"]: r for r in c.portal.call(svc(c).storage.list_devices)}
    assert rows["shared:x1"]["transport"] == "bench_other"


def test_listing_and_ownership_survive_a_restart(settings: Settings) -> None:
    with started(settings) as c:
        for d in ("bench:a1", "bench:a2", "shared:x1", "shared:x2"):
            seen(c, d)
        seen(c, "spare:b1", transport="bench_other")
        listed(c, ["bench:a1"])  # unlists a2 and both shared devices, not spare:b1
        report(c, "shared:x1", {"temperature": 2.0}, transport="bench_other")
        available(c, "shared:x2", transport="bench_other")
    with started(settings) as c:
        reg = svc(c).registry
        assert reg.get("bench:a1").in_catalog and not reg.get("bench:a2").in_catalog
        assert reg.get("spare:b1").in_catalog
        for d in ("shared:x1", "shared:x2"):
            assert reg.get(d).in_catalog, d
            assert reg.get(d).transport == "bench_other", d


def test_write_failed_ends_the_settings_request_failed(c: TestClient) -> None:
    seen(c, "bench:a1", specs={"level": LEVEL})
    sent = mqtt(c)
    r = c.put("/api/v1/devices/bench:a1/remote-settings/level", json={"value": 40}, headers=OP)
    assert r.status_code == 202, r.text
    assert sent.sent == [("bench/a1/set", {"level": 40})]
    failed(c, "bench:a1", r.json()["id"])
    out = c.get("/api/v1/devices/bench:a1/remote-settings", headers=OP).json()
    assert out[0]["request"]["status"] == "failed"


def test_a_health_event_publishes_the_transport_entry(c: TestClient) -> None:
    events: list[dict[str, Any]] = []
    publish = svc(c).bus.publish

    def spy(event: str, data: dict[str, Any]) -> None:
        if event == "transport":
            events.append(data)
        publish(event, data)

    svc(c).bus.publish = spy
    send(c, "bench/health", {"upstream": "offline"})
    assert events[-1]["kind"] == "bench" and events[-1]["upstream"] == "offline"


def test_an_ignored_message_is_neither_applied_nor_counted(c: TestClient) -> None:
    before = sum(dropped("bench", r) for r in ("parse", "size"))
    send(c, "bench/ignored", {"anything": 1})
    assert sum(dropped("bench", r) for r in ("parse", "size")) == before


# ---------------------------------------------------------------- criterion 17: refusals


@pytest.mark.parametrize(
    ("send_it", "reason"),
    [
        (lambda c: seen(c, "other:x1", transport="bench"), "namespace"),
        (lambda c: report(c, "other:x1", {"t": 1}, transport="bench"), "namespace"),
        (lambda c: available(c, "spare:x1", transport="bench"), "namespace"),
        (lambda c: seen(c, "bench:Upper"), "pattern"),
        (lambda c: report(c, "bench:" + "a" * 33, {"t": 1}), "pattern"),
        (lambda c: seen(c, "bench:a1", replaces="spare:x1"), "namespace"),
        (lambda c: seen(c, "bench:a1", replaces="bench:BAD"), "pattern"),
    ],
)
def test_an_event_outside_the_transports_ids_is_dropped_and_counted(
    c: TestClient, send_it: Any, reason: str
) -> None:
    before = dropped("bench", reason)
    ids = {d.id for d in svc(c).registry.by_id.values()}
    send_it(c)
    assert dropped("bench", reason) == before + 1
    assert {d.id for d in svc(c).registry.by_id.values()} == ids


def test_replacing_another_transports_device_is_dropped_and_counted(c: TestClient) -> None:
    report(c, "shared:x1", {"temperature": 1.0}, transport="bench_other")
    before = dropped("bench", "foreign")
    seen(c, "bench:a1", replaces="shared:x1", transport="bench")
    assert dropped("bench", "foreign") == before + 1
    assert svc(c).registry.get("bench:a1") is None
    assert svc(c).registry.get("shared:x1") is not None


def test_past_the_device_cap_a_new_id_is_dropped_by_any_event(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENSABLE_BENCH_MAX_DEVICES", "2")
    with started(settings) as c:
        seen(c, "bench:a1")
        report(c, "bench:tmp-1", {"temperature": 1.0})
        before = dropped("bench", "cap")
        seen(c, "bench:a3")
        report(c, "bench:a4", {"temperature": 1.0})
        available(c, "bench:a5")
        assert dropped("bench", "cap") == before + 3
        assert svc(c).registry.get("bench:a3") is None
        report(c, "bench:a1", {"temperature": 4.0})  # a device it has still reports
        assert device(c, "bench:a1")["state"] == {"temperature": 4.0}
        report(c, "spare:b1", {"temperature": 1.0})  # another transport's cap is its own
        assert svc(c).registry.get("spare:b1") is not None


def test_a_message_over_its_topics_limit_is_dropped_and_counted(c: TestClient) -> None:
    pad = "x" * (64 * 1024)
    before = dropped("bench", "size")
    report(c, "bench:a1", {"note": pad})
    assert dropped("bench", "size") == before + 1
    assert svc(c).registry.get("bench:a1") is None
    report(c, "bench:a1", {"note": pad[:60_000]})
    assert dropped("bench", "size") == before + 1
    send(c, "bench/big", b"x" * (100 * 1024))  # its topic takes up to 1 MiB
    assert dropped("bench", "size") == before + 1
    send(c, "bench/big", b"x" * ((1 << 20) + 1))
    assert dropped("bench", "size") == before + 2


@pytest.mark.parametrize("payload", [b"not json", b"[1, 2]"])
def test_a_message_the_transport_cannot_parse_is_dropped_and_counted(
    c: TestClient, payload: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    before = dropped("bench", "parse")
    with caplog.at_level(logging.WARNING):
        send(c, "bench/state", payload)
    assert dropped("bench", "parse") == before + 1
    assert "bench" in caplog.text


def test_an_unknown_topic_is_a_parse_failure(c: TestClient) -> None:
    before = dropped("bench", "parse")
    send(c, "bench/nonsense", {})
    assert dropped("bench", "parse") == before + 1


@pytest.mark.parametrize("name", ["a+b", "a/#", "a//b"])
def test_a_write_to_a_topic_with_a_wildcard_or_empty_segment_is_refused(
    c: TestClient, name: str
) -> None:
    seen(c, "bench:a1", name, specs={"state": SWITCH})
    sent = mqtt(c)
    r = c.post(
        "/api/v1/devices/bench:a1/commands", json={"property": "state", "value": "ON"}, headers=OP
    )
    assert r.status_code == 503, r.text
    assert sent.sent == []


# ---------------------------------------------------------------- criterion 12: not enabled


@pytest.fixture
def orphan(settings: Settings) -> Iterator[TestClient]:
    """A bench device with a pending settings request, then a restart with bench off."""
    with started(settings) as c:
        seen(c, "bench:a1", "porch", specs={"level": LEVEL, "state": SWITCH, "temperature": TEMP})
        report(c, "bench:a1", {"temperature": 9.5})
        mqtt(c)
        r = c.put("/api/v1/devices/bench:a1/remote-settings/level", json={"value": 40}, headers=OP)
        assert r.status_code == 202, r.text
        seen(c, "spare:b1", "shed", specs={"temperature": TEMP})
    with started(settings, "bench_other") as c:
        yield c


def test_a_device_whose_transport_is_not_enabled_keeps_its_readings(orphan: TestClient) -> None:
    d = device(orphan, "bench:a1")
    assert d["state"]["temperature"] == 9.5 and d["transport"] == "bench"


GATED = [
    ("post", "/commands", {"property": "state", "value": "ON"}),
    ("put", "/remote-settings/level", {"value": 10}),
    ("put", "/name", {"name": "porch2"}),
    ("delete", "", None),
    ("get", "/messages", None),
]


def _call(c: TestClient, method: str, device_id: str, path: str, body: Any, headers: Any) -> Any:
    kw: dict[str, Any] = {"headers": headers}
    if body is not None:
        kw["json"] = body
    return c.request(method, f"/api/v1/devices/{device_id}{path}", **kw)


@pytest.mark.parametrize(("method", "path", "body"), GATED)
def test_a_device_whose_transport_is_not_enabled_answers_409(
    orphan: TestClient, method: str, path: str, body: Any
) -> None:
    r = _call(orphan, method, "bench:a1", path, body, ADMIN)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Bench is not enabled"


@pytest.mark.parametrize(("method", "path", "body"), GATED)
def test_an_unknown_device_or_a_missing_role_answers_before_the_409(
    orphan: TestClient, method: str, path: str, body: Any
) -> None:
    assert _call(orphan, method, "bench:nope", path, body, ADMIN).status_code == 404
    viewer = {**H, "X-Test-User": "viewer@example.com"}
    assert _call(orphan, method, "bench:a1", path, body, viewer).status_code == 403


def test_a_device_whose_transport_is_not_enabled_has_its_pending_settings_cancelled(
    orphan: TestClient,
) -> None:
    orphan.portal.call(svc(orphan).remote.sweep)
    assert svc(orphan).remote.get("bench:a1", "level").status == "cancelled"


def test_the_route_gates_come_before_the_409(settings: Settings) -> None:
    with started(settings) as c:
        seen(c, "bench:a1", specs={"state": SWITCH})
    with started(settings, "bench_other", features={"control": False, "pairing": False}) as c:
        cmd = {"property": "state", "value": "ON"}
        r = c.post("/api/v1/devices/bench:a1/commands", json=cmd, headers=OP)
        assert r.status_code == 403
        assert c.delete("/api/v1/devices/bench:a1", headers=ADMIN).status_code == 403
        r = c.post("/api/v1/devices/bench:nope/commands", json=cmd, headers=OP)
        assert r.status_code == 403
        assert c.get("/api/v1/devices/bench:nope/messages", headers=ADMIN).status_code == 404


@pytest.mark.parametrize(
    ("method", "path", "body", "action"),
    [
        ("put", "/name", {"name": "shed2"}, "rename"),
        ("delete", "", None, "remove"),
        ("get", "/messages", None, "raw_messages"),
    ],
)
def test_a_transport_without_the_flag_answers_409(
    c: TestClient, method: str, path: str, body: Any, action: str
) -> None:
    seen(c, "spare:b1", "shed")
    kw: dict[str, Any] = {"headers": ADMIN}
    if body is not None:
        kw["json"] = body
    r = c.request(method, f"/api/v1/devices/spare:b1{path}", **kw)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == f"Bench other does not support {action}"


def test_rename_and_remove_go_to_the_owning_transport(c: TestClient) -> None:
    seen(c, "bench:a1", "porch")
    r = c.put("/api/v1/devices/bench:a1/name", json={"name": "porch2"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = c.delete("/api/v1/devices/bench:a1?force=true", headers=ADMIN)
    assert r.status_code == 204, r.text
    running = svc(c).transports.running("bench")
    assert running.renamed == [("bench:a1", "porch2")]
    assert running.removed == [("bench:a1", True)]


def test_a_transport_refusal_answers_its_status(c: TestClient) -> None:
    seen(c, "bench:a1", "porch")
    svc(c).transports.running("bench").refuse = 504
    r = c.put("/api/v1/devices/bench:a1/name", json={"name": "porch2"}, headers=ADMIN)
    assert r.status_code == 504 and r.json()["detail"] == "refused"


# ---------------------------------------------------------------- criterion 13: enabling


def test_an_unknown_transport_fails_startup_naming_it(settings: Settings) -> None:
    s = settings.model_copy(update={"transports": ["bench", "nope"]})
    with pytest.raises(ValueError, match="'nope'"):
        create_app(s, site_config(), verifier=HeaderVerifier(), transports=[BENCH])


def test_with_no_transport_enabled_the_app_warns_at_startup(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    s = settings.model_copy(update={"transports": []})
    app = create_app(
        s, site_config(), verifier=HeaderVerifier(), background=False, transports=[BENCH]
    )
    with caplog.at_level(logging.WARNING), TestClient(app, base_url="https://sensable.test"):
        pass
    assert "no transport is enabled" in caplog.text


def test_transports_are_read_from_the_environment_as_a_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SENSABLE_TRANSPORTS", '["bench","bench_other"]')
    assert Settings().transports == ["bench", "bench_other"]
    monkeypatch.delenv("SENSABLE_TRANSPORTS")
    assert Settings().transports == []


# ---------------------------------------------------------------- criterion 36: the API


def test_the_site_lists_each_enabled_transport(settings: Settings) -> None:
    with started(settings, "bench") as c:
        site = c.get("/api/v1/site", headers=H).json()
    assert "bridge" not in site
    assert site["transports"] == [
        {
            "kind": "bench",
            "title": "Bench",
            "experimental": False,
            "capabilities": sorted(
                [
                    "commands",
                    "complete_list",
                    "firmware",
                    "maintenance",
                    "pairing",
                    "raw_messages",
                    "remove",
                    "rename",
                    "settings",
                ]
            ),
            "connected": False,
            "upstream": None,
            "facts": [{"label": "Bench", "value": "bench"}],
            "details": {},
        }
    ]


def test_a_command_answers_no_topic(c: TestClient) -> None:
    seen(c, "bench:a1", "porch", specs={"state": SWITCH})
    sent = mqtt(c)
    r = c.post(
        "/api/v1/devices/bench:a1/commands", json={"property": "state", "value": "ON"}, headers=OP
    )
    assert r.status_code == 202, r.text
    assert "topic" not in r.json() and r.json()["payload"] == {"state": "ON"}
    assert sent.sent == [("bench/porch/set", {"state": "ON"})]


def test_readyz_needs_every_enabled_transport_connected(settings: Settings) -> None:
    with started(settings, "bench") as c:
        r = c.get("/readyz")
        assert r.status_code == 503 and r.json()["checks"]["mqtt"] is False
        svc(c).transports.connection("bench").connected = True
        assert c.get("/readyz").json()["checks"]["mqtt"] is True
    s = settings.model_copy(update={"transports": []})
    app = create_app(
        s, site_config(), verifier=HeaderVerifier(), background=False, transports=[BENCH]
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        assert c.get("/readyz").json()["checks"]["mqtt"] is True


def test_messages_are_counted_by_transport_with_no_invalid_kind(c: TestClient) -> None:
    def count(kind: str) -> float:
        v = REGISTRY.get_sample_value(
            "sensable_mqtt_messages_total", {"transport": "bench", "kind": kind}
        )
        return v or 0.0

    before = count("state")
    report(c, "bench:a1", {"temperature": 1.0})
    assert count("state") == before + 1
    send(c, "bench/state", b"not json")
    assert (
        REGISTRY.get_sample_value(
            "sensable_mqtt_messages_total", {"transport": "bench", "kind": "invalid"}
        )
        is None
    )
