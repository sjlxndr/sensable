# SPDX-License-Identifier: Apache-2.0
"""The `features` area: control, pairing, metrics and firmware updates behind one switch
(docs/specs/features-switch.md)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, MetaData, Table, select
from sqlalchemy.exc import DBAPIError

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.storage import repo
from sensable.storage.tables import audit_log

from .conftest import HeaderVerifier, site_config
from .transports import ID, TRANSPORTS, devices

H = {"X-Requested-With": "sensable"}
F = "/api/v1/features"
IMPORT = "/api/v1/features/import"
COMMAND = "/api/v1/devices/greenhouse_plug/commands"
REMOVE = f"/api/v1/devices/{ID['outdoor_th']}"
ADMIN = "admin@example.com"


def start(settings: Settings, cfg: SiteConfig | None = None) -> TestClient:
    app = create_app(
        settings,
        cfg or site_config(),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    c = TestClient(app, base_url="https://sensable.test")
    c.headers.update({"X-Test-User": ADMIN})
    return c


@pytest.fixture
def events(settings: Settings) -> Iterator[tuple[TestClient, list[str]]]:
    with start(settings, site_config(features={"pairing": True})) as c:
        sent: list[str] = []
        c.app.state.svc.bus.publish = lambda event, data: sent.append(event)  # type: ignore[attr-defined]
        yield c, sent


def audits(c: TestClient) -> list[dict[str, Any]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]

    async def rows() -> list[dict[str, Any]]:
        async with svc.storage.engine.connect() as conn:
            res = await conn.execute(
                select(audit_log)
                .where(audit_log.c.action.like("features.%"))
                .order_by(audit_log.c.id)
            )
            return [dict(r._mapping) for r in res]

    return c.portal.call(rows)


def switch(c: TestClient) -> Any:
    return c.post(IMPORT, headers=H)


def values(body: dict[str, Any]) -> dict[str, bool]:
    return {k: body[k] for k in ("control", "pairing", "metrics")}


# ---------------------------------------------------------------- before the switch
def test_before_the_switch_the_file_and_env_decide(settings: Settings) -> None:
    off = settings.model_copy(update={"metrics_enabled": False})
    with start(off, site_config(features={"pairing": True})) as c:
        assert c.get("/api/v1/site").json()["features_source"] == "config"
        body = c.get(F).json()
        assert body["source"] == "config"
        assert values(body) == {"control": False, "pairing": True, "metrics": False}
        assert body["firmware"] is False
        assert body["changed"] == {
            "control": None,
            "pairing": None,
            "metrics": None,
            "firmware": None,
        }
        assert c.get(IMPORT).json() == {
            "control": False,
            "pairing": True,
            "metrics": False,
            "firmware": False,
        }
        assert c.get("/metrics").status_code == 404
        assert audits(c) == []


# ---------------------------------------------------------------- the switch
def test_switch_copies_the_values_once(events: tuple[TestClient, list[str]]) -> None:
    c, sent = events
    r = switch(c)
    assert r.status_code == 200
    copied = {"control": False, "pairing": True, "metrics": True, "firmware": False}
    assert r.json() == copied
    assert sent == ["site"]
    rows = audits(c)
    assert [(a["action"], a["actor"], a["detail"]) for a in rows] == [
        ("features.import", ADMIN, copied)
    ]
    body = c.get(F).json()
    assert body["source"] == "database"
    assert values(body) == {"control": False, "pairing": True, "metrics": True}
    for key in ("control", "pairing", "metrics", "firmware"):
        assert body["changed"][key]["by"] == ADMIN
        assert body["changed"][key]["value"] is body[key]
        assert body["changed"][key]["at"]
    assert c.get("/api/v1/site").json()["features_source"] == "database"
    assert switch(c).status_code == 409
    assert c.get(IMPORT).status_code == 409
    assert len(audits(c)) == 1


def test_after_the_switch_the_file_and_env_are_ignored(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with start(settings) as c:
        assert switch(c).status_code == 200
        assert c.patch(F, json={"pairing": True}, headers=H).status_code == 200
    changed = settings.model_copy(update={"metrics_enabled": False})
    cfg = site_config(features={"control": True, "pairing": False})
    with caplog.at_level(logging.WARNING), start(changed, cfg) as c:
        body = c.get(F).json()
        assert values(body) == {"control": False, "pairing": True, "metrics": True}
        assert c.get("/metrics").status_code == 200
        r = c.post(COMMAND, json={"property": "state", "value": "OFF"}, headers=H)
        assert r.status_code == 403
    warned = [r.getMessage() for r in caplog.records if "features" in r.getMessage()]
    assert any("config/sensable.yaml" in m and "SENSABLE_METRICS_ENABLED" in m for m in warned), (
        warned
    )


def test_no_warning_when_neither_file_sets_them(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with start(settings) as c:
        assert switch(c).status_code == 200
    unset = Settings(
        database_url=settings.database_url, static_dir=None, public_url="https://sensable.test"
    )
    with caplog.at_level(logging.WARNING), start(unset, site_config()):
        pass
    assert not [r for r in caplog.records if "features-switch.md" in r.getMessage()]


# ---------------------------------------------------------------- changing
def test_patch_changes_audits_and_announces(events: tuple[TestClient, list[str]]) -> None:
    c, sent = events
    assert switch(c).status_code == 200
    before = c.get(F).json()["changed"]["pairing"]
    sent.clear()
    r = c.patch(F, json={"control": True, "pairing": True, "metrics": False}, headers=H)
    assert r.status_code == 200
    assert values(r.json()) == {"control": True, "pairing": True, "metrics": False}
    assert sent == ["site"]
    updates = [a for a in audits(c) if a["action"] == "features.update"]
    assert [(a["target"], a["detail"]) for a in updates] == [
        ("control", {"value": True}),
        ("metrics", {"value": False}),
    ]
    body = c.get(F).json()
    assert body["changed"]["control"]["value"] is True
    assert body["changed"]["metrics"]["value"] is False
    assert body["changed"]["pairing"] == before
    assert body["changed"]["control"]["at"] >= body["changed"]["pairing"]["at"]


def test_an_empty_patch_changes_nothing(events: tuple[TestClient, list[str]]) -> None:
    c, sent = events
    assert switch(c).status_code == 200
    sent.clear()
    r = c.patch(F, json={}, headers=H)
    assert r.status_code == 200
    assert values(r.json()) == {"control": False, "pairing": True, "metrics": True}
    assert [a["action"] for a in audits(c)] == ["features.import"]


def test_patch_takes_effect_without_a_restart(settings: Settings) -> None:
    with start(settings) as c:
        devices(c)
        sent: list[tuple[str, dict[str, Any]]] = []

        async def fake_write(dev: Any, key: str, value: Any) -> None:
            sent.append((dev.friendly_name, {key: value}))

        c.app.state.svc.transports.running("bench").write = fake_write  # type: ignore[attr-defined]
        assert switch(c).status_code == 200
        cmd = {"property": "state", "value": "OFF"}
        assert c.post(COMMAND, json=cmd, headers=H).status_code == 403
        assert c.patch(F, json={"control": True}, headers=H).status_code == 200
        assert c.post(COMMAND, json=cmd, headers=H).status_code == 202
        assert c.patch(F, json={"control": False}, headers=H).status_code == 200
        assert c.post(COMMAND, json=cmd, headers=H).status_code == 403

        assert c.delete(REMOVE, headers=H).status_code == 403
        assert c.patch(F, json={"pairing": True}, headers=H).status_code == 200
        r = c.delete(REMOVE, headers=H)
        assert r.status_code != 403, r.json()
        assert c.patch(F, json={"pairing": False}, headers=H).status_code == 200
        assert c.delete(REMOVE, headers=H).status_code == 403

        assert c.get("/metrics").status_code == 200
        assert c.patch(F, json={"metrics": False}, headers=H).status_code == 200
        assert c.get("/metrics").status_code == 404
        assert c.patch(F, json={"metrics": True}, headers=H).status_code == 200
        assert c.get("/metrics").status_code == 200


# ---------------------------------------------------------------- refusals (Threat model)
@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_refusal_1_admins_only(settings: Settings, user: str) -> None:
    with start(settings) as c:
        who = {**H, "X-Test-User": user}
        assert c.get(F, headers=who).status_code == 403
        assert c.get(IMPORT, headers=who).status_code == 403
        assert c.post(IMPORT, headers=who).status_code == 403
        assert c.get(F).json()["source"] == "config"
        assert switch(c).status_code == 200
        assert c.patch(F, json={"control": True}, headers=who).status_code == 403
        assert c.get(F).json()["control"] is False
        assert [a["action"] for a in audits(c)] == ["features.import"]


def test_refusal_1_no_identity(settings: Settings) -> None:
    with start(settings) as c:
        c.headers.pop("X-Test-User")
        assert c.get(F).status_code == 401
        assert c.get(IMPORT).status_code == 401
        assert c.post(IMPORT, headers=H).status_code == 401
        assert c.patch(F, json={"control": True}, headers=H).status_code == 401
        assert audits(c) == []


def test_refusal_2_patch_needs_the_switch(settings: Settings) -> None:
    with start(settings) as c:
        r = c.patch(F, json={"control": True}, headers=H)
        assert r.status_code == 409 and "features/import" in r.json()["detail"]
        assert c.patch(F, json={"control": "on"}, headers=H).status_code == 422
        assert c.get(F).json()["control"] is False
        assert audits(c) == []


@pytest.mark.parametrize(
    "body",
    [
        {"control": "true"},
        {"control": 1},
        {"pairing": None},
        {"metrics": "yes"},
        {"api_docs": True},
        {"control": True, "push": True},
    ],
)
def test_refusal_3_booleans_and_known_keys_only(settings: Settings, body: dict[str, Any]) -> None:
    with start(settings) as c:
        assert switch(c).status_code == 200
        assert c.patch(F, json=body, headers=H).status_code == 422
        assert values(c.get(F).json()) == {"control": False, "pairing": False, "metrics": True}
        assert [a["action"] for a in audits(c)] == ["features.import"]


@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Requested-With": "XMLHttpRequest"}, {**H, "Origin": "https://evil.example"}],
)
def test_refusal_4_csrf(settings: Settings, headers: dict[str, str]) -> None:
    with start(settings) as c:
        assert c.post(IMPORT, headers=headers).status_code == 403
        assert c.get(F).json()["source"] == "config"
        assert switch(c).status_code == 200
        assert c.patch(F, json={"control": True}, headers=headers).status_code == 403
        assert c.get(F).json()["control"] is False
        assert [a["action"] for a in audits(c)] == ["features.import"]


def test_refusal_5_metrics_off_is_404_from_either_source(settings: Settings) -> None:
    off = settings.model_copy(update={"metrics_enabled": False})
    with start(off) as c:
        r = c.get("/metrics")
        assert r.status_code == 404
        assert r.headers["content-type"].startswith("application/problem+json")
        assert switch(c).status_code == 200
        assert c.get("/metrics").status_code == 404


# ---------------------------------------------------------------- one write at a time
def test_concurrent_patches_both_apply(settings: Settings) -> None:
    with start(settings) as c:
        assert switch(c).status_code == 200
        f = c.app.state.svc.features  # type: ignore[attr-defined]

        async def both() -> None:
            await asyncio.gather(
                f.update(ADMIN, {"control": True}), f.update(ADMIN, {"pairing": True})
            )

        c.portal.call(both)
        assert values(c.get(F).json()) == {"control": True, "pairing": True, "metrics": True}
        updates = sorted(a["target"] for a in audits(c) if a["action"] == "features.update")
        assert updates == ["control", "pairing"]
    with start(settings) as c:
        assert values(c.get(F).json()) == {"control": True, "pairing": True, "metrics": True}


def test_concurrent_switches_copy_once(settings: Settings) -> None:
    with start(settings) as c:
        f = c.app.state.svc.features  # type: ignore[attr-defined]

        async def both() -> list[Any]:
            return await asyncio.gather(f.import_(ADMIN), f.import_(ADMIN), return_exceptions=True)

        got = c.portal.call(both)
        refused = [g for g in got if isinstance(g, Exception)]
        assert len(refused) == 1 and getattr(refused[0], "status", None) == 409
        assert [a["action"] for a in audits(c)] == ["features.import"]


def test_a_failed_audit_write_stores_nothing(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with start(settings) as c:
        assert switch(c).status_code == 200
        svc = c.app.state.svc  # type: ignore[attr-defined]
        # Same columns, but no such table: the insert fails in the database, after the kv write.
        cols = [Column(col.name, col.type) for col in audit_log.columns]
        missing = Table("audit_log_missing", MetaData(), *cols)
        monkeypatch.setattr(repo, "audit_log", missing)
        with pytest.raises(DBAPIError):
            c.portal.call(svc.features.update, ADMIN, {"control": True})
        monkeypatch.undo()
        assert c.get(F).json()["control"] is False
    with start(settings) as c:
        assert c.get(F).json()["control"] is False
