# SPDX-License-Identifier: Apache-2.0
"""The temperature unit and retention move into Sensable behind their one-way switch
(docs/specs/units-retention.md)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, insert, select, text

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.push import generate_vapid_pem
from sensable.storage import repo
from sensable.storage.repo import ROLLUP_KEY, utcnow
from sensable.storage.tables import audit_log, kv, messages, readings

from .conftest import HeaderVerifier, site_config
from .transports import ID, TRANSPORTS, devices, message, report

H = {"X-Requested-With": "sensable", "Origin": "https://sensable.test"}
URL = "/api/v1/site/settings"
IMPORT = "/api/v1/site/units-retention/import"
IMPACT = "/api/v1/site/units-retention/impact"
ADMIN = "admin@example.com"
UNITS = {"temperature": "fahrenheit"}
RETENTION = {"raw_messages": "20d", "readings": "100d"}
FILE = {"units": UNITS, "retention": RETENTION}
ACTIONS = ["units_retention.import", "site_settings.update"]


def file_config(**over: Any) -> SiteConfig:
    return site_config(**{**FILE, **over})


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(
        settings,
        cfg or file_config(),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": ADMIN})
        yield c


@pytest.fixture
def c(settings: Settings) -> Iterator[TestClient]:
    with stack(settings) as client:
        yield client


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def switch(c: TestClient, user: str = ADMIN) -> Any:
    return c.post(IMPORT, headers={**H, "X-Test-User": user})


def patch(c: TestClient, body: Any) -> Any:
    return c.patch(URL, json=body, headers=H)


def published(c: TestClient) -> list[str]:
    sent: list[str] = []
    bus = svc(c).bus
    real = bus.publish

    def spy(event: str, data: dict[str, Any]) -> None:
        sent.append(event)
        real(event, data)

    bus.publish = spy
    return sent


def audits(c: TestClient) -> list[tuple[str, str, str | None, Any]]:
    async def rows() -> list[tuple[str, str, str | None, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            res = await conn.execute(
                select(audit_log).where(audit_log.c.action.in_(ACTIONS)).order_by(audit_log.c.id)
            )
            return [(r.actor, r.action, r.target, r.detail) for r in res]

    return c.portal.call(rows)  # type: ignore[union-attr,no-any-return]


def kv_keys(c: TestClient) -> set[str]:
    async def rows() -> set[str]:
        async with svc(c).storage.engine.connect() as conn:
            return {r.key for r in await conn.execute(select(kv.c.key))}

    return c.portal.call(rows)  # type: ignore[union-attr,no-any-return]


def in_force(c: TestClient) -> dict[str, Any]:
    body = c.get(URL).json()
    return {"units": body["units"], "retention": body["retention"]}


def prune_calls(c: TestClient) -> list[tuple[timedelta, timedelta]]:
    """The durations each `maintain_once` pass hands to `prune`."""
    from sensable.api.app import maintain_once

    calls: list[tuple[timedelta, timedelta]] = []

    async def spy(raw: timedelta, keep: timedelta, now: datetime | None = None) -> None:
        calls.append((raw, keep))

    svc(c).storage.prune = spy
    c.portal.call(maintain_once, svc(c))  # type: ignore[union-attr]
    return calls


def fired_body(c: TestClient) -> str:
    """The body of the push the admin, who has no unit of their own, gets for the greenhouse
    rule firing on 3 °C."""
    devices(c)
    n = svc(c).notifier
    n.private_pem = generate_vapid_pem()
    sent: list[dict[str, Any]] = []

    async def fake_send(sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal") -> bool:
        sent.append(msg)
        return True

    n.send = fake_send
    c.get("/api/v1/me")
    user = c.portal.call(svc(c).storage.ensure_user, ADMIN, None)  # type: ignore[union-attr]
    c.portal.call(  # type: ignore[union-attr]
        svc(c).storage.add_push_subscription,
        user["id"],
        "https://push.example.net/a",
        "p",
        "a",
        "UA",
    )
    t0 = utcnow()
    c.portal.call(  # type: ignore[union-attr]
        svc(c).transports.handle, *message(ID["greenhouse_th"], {"temperature": 3.0}), t0
    )
    c.portal.call(svc(c).alerts.tick, t0 + timedelta(minutes=11))  # type: ignore[union-attr]
    [msg] = [m for m in sent if m["kind"] == "fired"]
    body: str = msg["body"]
    return body


# ---------------------------------------------------------------- before the switch
def test_before_the_switch_the_file_decides(c: TestClient) -> None:
    body = c.get(URL).json()
    assert body["units"] == UNITS
    assert body["retention"] == RETENTION
    assert body["units_retention_source"] == "config"
    assert c.get("/api/v1/site").json()["units"] == UNITS
    assert c.get(IMPORT).json() == FILE
    assert audits(c) == []


def test_before_the_switch_the_prune_takes_the_files_periods(c: TestClient) -> None:
    assert prune_calls(c) == [(timedelta(days=20), timedelta(days=100))]


@pytest.mark.parametrize(
    "body",
    [
        {"units": {"temperature": "celsius"}},
        {"retention": {"readings": "200d"}},
        {"units": {}},
        {"retention": {}},
        {"retention": {"raw_messages": "40d"}, "branding": {"description": "Ours"}},
    ],
)
def test_a_patch_holding_units_or_retention_before_the_switch_is_409(
    c: TestClient, body: dict[str, Any]
) -> None:
    r = patch(c, body)
    assert r.status_code == 409, r.text
    assert audits(c) == []
    assert not kv_keys(c) & {"units", "retention", "units_retention.source", "branding"}
    assert in_force(c) == FILE


def test_an_invalid_body_is_422_even_before_the_switch(c: TestClient) -> None:
    assert patch(c, {"retention": {"readings": "1d"}}).status_code == 422
    assert patch(c, {"units": {"temperature": "kelvin"}}).status_code == 422


# ---------------------------------------------------------------- the switch
def test_the_switch_copies_the_values_once(c: TestClient) -> None:
    sent = published(c)
    r = switch(c)
    assert r.status_code == 200, r.text
    assert r.json() == FILE
    assert sent == ["site"]
    assert audits(c) == [(ADMIN, "units_retention.import", None, FILE)]
    body = c.get(URL).json()
    assert body["units_retention_source"] == "database"
    assert in_force(c) == FILE
    assert body["site_source"] == "config"  # the name and time zone have their own switch
    assert switch(c).status_code == 409
    assert c.get(IMPORT).status_code == 409
    assert len(audits(c)) == 1


def test_concurrent_switches_copy_once(c: TestClient) -> None:
    site = svc(c).site_settings

    async def both() -> list[Any]:
        return await asyncio.gather(
            site.import_units_retention(ADMIN),
            site.import_units_retention(ADMIN),
            return_exceptions=True,
        )

    got = c.portal.call(both)  # type: ignore[union-attr]
    refused = [g for g in got if isinstance(g, Exception)]
    assert len(refused) == 1 and getattr(refused[0], "status", None) == 409
    assert [a[1] for a in audits(c)] == ["units_retention.import"]


def test_the_switch_copies_a_period_outside_the_bounds_as_it_is(settings: Settings) -> None:
    cfg = file_config(retention={"raw_messages": "12h", "readings": "36h"})
    with stack(settings, cfg) as c:
        assert switch(c).json()["retention"] == {"raw_messages": "12h", "readings": "36h"}
        assert prune_calls(c) == [(timedelta(hours=12), timedelta(hours=36))]
        assert patch(c, {"units": {"temperature": "celsius"}}).status_code == 200
        assert in_force(c)["retention"] == {"raw_messages": "12h", "readings": "36h"}
        assert patch(c, {"retention": {"readings": "36h"}}).status_code == 422


def test_after_the_switch_the_file_is_ignored(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
    changed = file_config(
        units={"temperature": "celsius"}, retention={"raw_messages": "5d", "readings": "9d"}
    )
    with caplog.at_level(logging.WARNING), stack(settings, changed) as c:
        assert in_force(c) == FILE
        assert c.get("/api/v1/site").json()["units"] == UNITS
        assert prune_calls(c) == [(timedelta(days=20), timedelta(days=100))]
    warned = [r.getMessage() for r in caplog.records if "units-retention.md" in r.getMessage()]
    assert any("units" in m and "retention" in m and "config/sensable.yaml" in m for m in warned)


def test_the_warning_names_the_one_section_the_file_holds(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
    only_retention = site_config(retention=RETENTION)
    with caplog.at_level(logging.WARNING), stack(settings, only_retention):
        pass
    [warned] = [r.getMessage() for r in caplog.records if "units-retention.md" in r.getMessage()]
    assert warned.startswith("ignoring retention in config/sensable.yaml"), warned


def test_no_warning_when_the_file_has_neither_section(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
    with caplog.at_level(logging.WARNING), stack(settings, site_config()):
        pass
    assert not [r for r in caplog.records if "units-retention.md" in r.getMessage()]


# ---------------------------------------------------------------- changing
def test_a_patch_changes_each_key_with_no_restart(settings: Settings) -> None:
    with stack(settings, file_config(units={"temperature": "celsius"})) as c:
        assert switch(c).status_code == 200
        sent = published(c)
        body = {
            "units": {"temperature": "fahrenheit"},
            "retention": {"raw_messages": "10d", "readings": "720h"},
        }
        r = patch(c, body)
        assert r.status_code == 200, r.text
        want = {"units": UNITS, "retention": {"raw_messages": "10d", "readings": "30d"}}
        assert {"units": r.json()["units"], "retention": r.json()["retention"]} == want
        assert sent.count("site") == 1
        assert c.get("/api/v1/site").json()["units"] == UNITS
        assert prune_calls(c) == [(timedelta(days=10), timedelta(days=30))]
        assert audits(c)[1:] == [
            (ADMIN, "site_settings.update", "units.temperature", {"value": "fahrenheit"}),
            (
                ADMIN,
                "site_settings.update",
                "retention.raw_messages",
                {"value": "10d", "was": "20d"},
            ),
            (ADMIN, "site_settings.update", "retention.readings", {"value": "30d", "was": "100d"}),
        ]
        assert (
            patch(c, {"retention": {"raw_messages": "10d", "readings": "31d"}}).status_code == 200
        )
        assert audits(c)[4:] == [
            (ADMIN, "site_settings.update", "retention.readings", {"value": "31d", "was": "30d"})
        ]


def test_a_push_takes_the_site_unit_in_force(settings: Settings) -> None:
    with stack(settings, file_config(units={"temperature": "celsius"})) as c:
        assert switch(c).status_code == 200
        assert patch(c, {"units": {"temperature": "fahrenheit"}}).status_code == 200
        body = fired_body(c)
        assert "°F" in body and "°C" not in body, body


@pytest.mark.parametrize("empty", [{"units": {}}, {"retention": {}}])
def test_an_empty_group_after_the_switch_changes_nothing(
    c: TestClient, empty: dict[str, Any]
) -> None:
    assert switch(c).status_code == 200
    sent = published(c)
    assert patch(c, empty).status_code == 200
    assert sent == []
    assert len(audits(c)) == 1


def test_a_change_survives_a_restart_with_a_different_file(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert patch(c, {"retention": {"readings": "50d"}}).status_code == 200
    other = file_config(retention={"raw_messages": "3d", "readings": "4d"})
    with stack(settings, other) as c:
        assert in_force(c) == {"units": UNITS, "retention": {**RETENTION, "readings": "50d"}}
        assert prune_calls(c) == [(timedelta(days=20), timedelta(days=50))]


@pytest.mark.parametrize(
    ("key", "accepted", "refused"),
    [
        ("raw_messages", ["1d", "24h", "3650d"], ["23h", "3651d"]),
        ("readings", ["2d", "48h", "3650d"], ["47h", "1d", "3651d"]),
    ],
)
def test_the_bounds(c: TestClient, key: str, accepted: list[str], refused: list[str]) -> None:
    assert switch(c).status_code == 200
    for v in accepted:
        assert patch(c, {"retention": {key: v}}).status_code == 200, v
    for v in refused:
        assert patch(c, {"retention": {key: v}}).status_code == 422, v


# ---------------------------------------------------------------- refusals
@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_only_an_admin_may_preview_switch_or_count(c: TestClient, user: str) -> None:
    assert c.get(IMPORT, headers={"X-Test-User": user}).status_code == 403
    assert switch(c, user).status_code == 403
    assert c.get(IMPACT, headers={"X-Test-User": user}).status_code == 403
    assert audits(c) == []
    assert c.get(URL).json()["units_retention_source"] == "config"


def test_the_switch_needs_the_csrf_header(c: TestClient) -> None:
    r = c.post(IMPORT)
    assert r.status_code == 403
    assert r.json()["detail"] == "CSRF check failed"
    assert audits(c) == []
    assert c.get(URL).json()["units_retention_source"] == "config"


@pytest.mark.parametrize(
    "body",
    [
        {"units": {"temperature": "kelvin"}},
        {"units": {"temperature": None}},
        {"units": {"temperature": 1}},
        {"units": {"scale": "celsius"}},
        {"units": None},
        {"retention": {"raw_messages": None}},
        {"retention": {"raw_messages": 86400}},
        {"retention": {"raw_messages": "30 days"}},
        {"retention": {"raw_messages": ""}},
        {"retention": {"readings": "-5d"}},
        {"retention": {"readings": "99999999999d"}},
        {"retention": {"rollups": "30d"}},
        {"retention": None},
    ],
)
def test_a_value_out_of_shape_is_422_and_writes_nothing(c: TestClient, body: Any) -> None:
    assert switch(c).status_code == 200
    r = patch(c, body)
    assert r.status_code == 422, r.text
    assert len(audits(c)) == 1
    assert in_force(c) == FILE


@pytest.mark.parametrize(
    "query",
    [
        {"raw_messages": "abc"},
        {"raw_messages": ""},
        {"raw_messages": "23h"},
        {"readings": "1d"},
        {"readings": "3651d"},
        {"raw_messages": "3651d"},
        {"raw_messages": "99999999999d"},
    ],
)
def test_the_impact_route_refuses_a_duration_out_of_shape(c: TestClient, query: Any) -> None:
    assert c.get(IMPACT, params=query).status_code == 422


# ---------------------------------------------------------------- what would be deleted
def seed(c: TestClient, *ages: timedelta) -> datetime:
    """One raw message and one reading of the greenhouse sensor at each age; returns now."""
    now = utcnow()
    for age in ages:
        c.portal.call(  # type: ignore[union-attr]
            partial(svc(c).storage.record_state, transport="bench"),
            "greenhouse_th",
            "greenhouse_th",
            now - age,
            {"temperature": 20.0},
            [("temperature", 20.0)],
            {"temperature": 20.0},
        )
    return now


def set_watermark(c: TestClient, at: datetime) -> None:
    async def go() -> None:
        async with svc(c).storage.engine.begin() as conn:
            await svc(c).storage._set_kv(conn, ROLLUP_KEY, at.isoformat())

    c.portal.call(go)  # type: ignore[union-attr]


def counts(c: TestClient) -> tuple[int, int]:
    async def go() -> tuple[int, int]:
        async with svc(c).storage.engine.connect() as conn:
            m = (await conn.execute(select(func.count()).select_from(messages))).scalar()
            r = (await conn.execute(select(func.count()).select_from(readings))).scalar()
            return int(m or 0), int(r or 0)

    return c.portal.call(go)  # type: ignore[union-attr,no-any-return]


AGES = (timedelta(days=40), timedelta(days=10), timedelta(hours=1))


def test_the_impact_counts_what_prune_would_delete(c: TestClient) -> None:
    now = seed(c, *AGES)
    set_watermark(c, now - timedelta(hours=1, minutes=30))
    r = c.get(IMPACT, params={"raw_messages": "20d", "readings": "5d"})
    assert r.status_code == 200, r.text
    assert r.json() == {"raw_messages": 1, "readings": 2}
    assert counts(c) == (3, 3)
    c.portal.call(svc(c).storage.prune, timedelta(days=20), timedelta(days=5))  # type: ignore[union-attr]
    assert counts(c) == (2, 1)


def test_the_impact_leaves_out_readings_not_yet_rolled_up(c: TestClient) -> None:
    now = seed(c, *AGES)
    set_watermark(c, now - timedelta(days=20))
    assert c.get(IMPACT, params={"readings": "5d"}).json()["readings"] == 1


def test_the_impact_counts_no_readings_before_the_first_rollup(c: TestClient) -> None:
    seed(c, *AGES)
    assert c.get(IMPACT, params={"raw_messages": "1d", "readings": "2d"}).json() == {
        "raw_messages": 2,
        "readings": 0,
    }


def test_the_impact_defaults_to_the_periods_in_force(c: TestClient) -> None:
    now = seed(c, *AGES)
    set_watermark(c, now)
    assert c.get(IMPACT).json() == {"raw_messages": 1, "readings": 0}
    assert counts(c) == (3, 3)


# ---------------------------------------------------------------- pruning in batches (#172)
OLD = tuple(timedelta(days=d) for d in (40, 39, 38, 37, 36))
NEW = (timedelta(hours=1), timedelta(hours=2))
DELETE = re.compile(r"^\s*DELETE FROM (messages|readings)\b", re.IGNORECASE)


@contextmanager
def deleted_per_transaction(c: TestClient) -> Iterator[list[dict[str, int]]]:
    """Rows each committed transaction deleted from messages and readings, from the engine's
    events."""
    engine = svc(c).storage.engine.sync_engine
    done: list[dict[str, int]] = []
    current = {"messages": 0, "readings": 0}

    def after(_conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if m := DELETE.match(statement):
            current[m.group(1).lower()] += cursor.rowcount

    def commit(_conn: Any) -> None:
        done.append(dict(current))
        current.update(messages=0, readings=0)

    event.listen(engine, "after_cursor_execute", after)
    event.listen(engine, "commit", commit)
    try:
        yield done
    finally:
        event.remove(engine, "after_cursor_execute", after)
        event.remove(engine, "commit", commit)


def test_prune_deletes_in_batches_of_prune_batch_rows(
    c: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repo, "PRUNE_BATCH", 2)
    now = seed(c, *OLD, *NEW)
    set_watermark(c, now)
    with deleted_per_transaction(c) as done:
        c.portal.call(  # type: ignore[union-attr]
            partial(svc(c).storage.prune, now=now), timedelta(days=20), timedelta(days=5)
        )
    assert counts(c) == (2, 2)
    assert sum(t["messages"] for t in done) == 5
    assert max(t["messages"] for t in done) <= 2
    if svc(c).storage.dialect == "sqlite":
        assert sum(t["readings"] for t in done) == 5
        assert max(t["readings"] for t in done) <= 2


class Boom(Exception):
    pass


def test_a_failed_batch_keeps_the_batches_before_it(
    c: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repo, "PRUNE_BATCH", 2)
    now = seed(c, *OLD, NEW[0])
    set_watermark(c, now)
    engine = svc(c).storage.engine.sync_engine
    seen = 0

    def fail_second(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        nonlocal seen
        if (m := DELETE.match(statement)) and m.group(1).lower() == "messages":
            seen += 1
            if seen == 2:
                raise Boom

    prune = partial(svc(c).storage.prune, now=now)
    event.listen(engine, "before_cursor_execute", fail_second)
    try:
        with pytest.raises(Boom):
            c.portal.call(prune, timedelta(days=20), timedelta(days=5))  # type: ignore[union-attr]
    finally:
        event.remove(engine, "before_cursor_execute", fail_second)
    assert counts(c)[0] == 4
    c.portal.call(prune, timedelta(days=20), timedelta(days=5))  # type: ignore[union-attr]
    assert counts(c)[0] == 1


def test_prune_drops_whole_timescaledb_chunks_before_the_cutoff(c: TestClient) -> None:
    storage = svc(c).storage
    if not storage.timescale:
        pytest.skip("TimescaleDB only")
    now = utcnow()
    rows = [
        {"device_id": "greenhouse_th", "property": "temperature", "ts": now - timedelta(hours=h)}
        for h in range(0, 40 * 24, 6)
    ]

    async def go() -> datetime:
        async with storage.engine.begin() as conn:
            await conn.execute(insert(readings), [{**r, "value": 20.0} for r in rows])
            await conn.execute(
                text(
                    "SELECT compress_chunk(c, if_not_compressed => true) FROM show_chunks('readings') c"
                )
            )
            starts = (
                (
                    await conn.execute(
                        text(
                            "SELECT range_start FROM timescaledb_information.chunks"
                            " WHERE hypertable_name = 'readings' ORDER BY range_start"
                        )
                    )
                )
                .scalars()
                .all()
            )
        # A cutoff 3.5 days into a chunk that has two whole chunks before it.
        return starts[2] + timedelta(days=3, hours=12)  # type: ignore[no-any-return]

    cutoff: datetime = c.portal.call(go)  # type: ignore[union-attr]
    set_watermark(c, now)

    async def state() -> tuple[int, int, int, int]:
        async with storage.engine.connect() as conn:
            before_chunks = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM timescaledb_information.chunks"
                        " WHERE hypertable_name = 'readings' AND range_end <= :cut"
                    ),
                    {"cut": cutoff},
                )
            ).scalar_one()
            spanning = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM timescaledb_information.chunks"
                        " WHERE hypertable_name = 'readings'"
                        " AND range_start < :cut AND range_end > :cut"
                    ),
                    {"cut": cutoff},
                )
            ).scalar_one()
            older = (
                await conn.execute(
                    select(func.count()).select_from(readings).where(readings.c.ts < cutoff)
                )
            ).scalar_one()
            newer = (
                await conn.execute(
                    select(func.count()).select_from(readings).where(readings.c.ts >= cutoff)
                )
            ).scalar_one()
            return before_chunks, spanning, older, newer

    chunks_before, spanning, older, newer = c.portal.call(state)  # type: ignore[union-attr]
    assert chunks_before >= 2 and spanning == 1 and older > 0
    c.portal.call(  # type: ignore[union-attr]
        partial(storage.prune, now=now), timedelta(days=20), now - cutoff
    )
    assert c.portal.call(state) == (0, 1, 0, newer)  # type: ignore[union-attr]


# ---------------------------------------------------------------- a pruned short window
# (docs/specs/pruned-raw-window.md)
T0 = datetime(2026, 11, 1, 12, tzinfo=UTC)
HOUR = timedelta(hours=1)
SERIES = f"/api/v1/devices/{quote(ID['greenhouse_th'], safe='')}/properties/temperature/readings"


def hourly_readings(c: TestClient, first: datetime, hours: int) -> None:
    """One temperature reading at half past each hour, starting at `first`'s hour."""
    for i in range(hours):
        report(c, ID["greenhouse_th"], {"temperature": float(i)}, at=first + i * HOUR + HOUR / 2)


def roll_up_and_prune(c: TestClient, keep: timedelta | None) -> None:
    """Roll up to `T0`, then, with `keep`, prune readings older than `T0 - keep`."""
    c.portal.call(svc(c).storage.rollup, T0)  # type: ignore[union-attr]
    if keep is not None:
        c.portal.call(svc(c).storage.prune, timedelta(days=3650), keep, T0)  # type: ignore[union-attr]


def series(c: TestClient, start: datetime, end: datetime, **params: Any) -> Any:
    r = c.get(SERIES, params={"from": start.isoformat(), "to": end.isoformat(), **params})
    assert r.status_code == 200, r.text
    return r.json()


def buckets(j: Any) -> list[tuple[str, int]]:
    return [(p["ts"], p["count"]) for p in j["items"]]


def at(ts: datetime) -> str:
    return ts.isoformat().replace("+00:00", "Z")


def test_a_short_window_wholly_past_the_cutoff_answers_hourly(c: TestClient) -> None:
    # Criterion 1.
    start = T0 - timedelta(days=5)
    hourly_readings(c, start, 24)
    roll_up_and_prune(c, timedelta(days=2))
    j = series(c, start, start + timedelta(days=1))
    assert j["resolution"] == "hour"
    assert buckets(j) == [(at(start + i * HOUR), 1) for i in range(24)]


def test_a_short_window_straddling_the_cutoff_answers_hourly_across_it(c: TestClient) -> None:
    # Criterion 2: the first day's readings are pruned, the second day's kept.
    start = T0 - timedelta(days=3)
    hourly_readings(c, start, 48)
    roll_up_and_prune(c, timedelta(days=2))
    j = series(c, start, start + timedelta(days=2))
    assert j["resolution"] == "hour"
    assert buckets(j) == [(at(start + i * HOUR), 1) for i in range(48)]


def first_reading_inside(c: TestClient) -> tuple[datetime, datetime]:
    hourly_readings(c, T0 - timedelta(hours=20), 20)
    return T0 - timedelta(days=1), T0


def hours_without_a_reading(c: TestClient) -> tuple[datetime, datetime]:
    report(c, ID["greenhouse_th"], {"temperature": 1.0}, at=T0 - timedelta(hours=23, minutes=30))
    report(c, ID["greenhouse_th"], {"temperature": 2.0}, at=T0 - timedelta(hours=5, minutes=30))
    return T0 - timedelta(days=1), T0


def from_mid_hour(c: TestClient) -> tuple[datetime, datetime]:
    # The bucket of `from`'s hour holds only a reading from before `from`.
    report(c, ID["greenhouse_th"], {"temperature": 1.0}, at=T0 - timedelta(hours=23, minutes=50))
    report(c, ID["greenhouse_th"], {"temperature": 2.0}, at=T0 - timedelta(hours=18, minutes=30))
    return T0 - timedelta(hours=23, minutes=45), T0


def nothing(c: TestClient) -> tuple[datetime, datetime]:
    # One reading, long before the window, so the device is listed.
    report(c, ID["greenhouse_th"], {"temperature": 1.0}, at=T0 - timedelta(days=10))
    return T0 - timedelta(days=1), T0


@pytest.mark.parametrize(
    "scenario", [first_reading_inside, hours_without_a_reading, from_mid_hour, nothing]
)
def test_a_short_window_nothing_was_pruned_from_stays_raw(c: TestClient, scenario: Any) -> None:
    # Criterion 3.
    start, end = scenario(c)
    roll_up_and_prune(c, None)
    j = series(c, start, end)
    assert j["resolution"] == "raw"
    raw = series(c, start, end, resolution="raw")
    assert j["items"] == raw["items"]


def test_a_pruned_window_keeps_its_last_limit_buckets_and_names_are_answered_as_asked(
    c: TestClient,
) -> None:
    # Criterion 5.
    start = T0 - timedelta(days=5)
    hourly_readings(c, start, 24)
    roll_up_and_prune(c, timedelta(days=2))
    end = start + timedelta(days=1)
    j = series(c, start, end, limit=5)
    assert j["resolution"] == "hour"
    assert buckets(j) == [(at(start + i * HOUR), 1) for i in range(19, 24)]
    raw = series(c, start, end, resolution="raw")
    assert (raw["resolution"], raw["items"]) == ("raw", [])
    hour = series(c, start, end, resolution="hour")
    assert hour["resolution"] == "hour" and len(hour["items"]) == 24


def test_a_pruned_window_holding_no_whole_hour_stays_raw(c: TestClient) -> None:
    # Out of scope in the spec: the bucket of its hour ends after `to`.
    start = T0 - timedelta(days=5)
    hourly_readings(c, start, 2)
    roll_up_and_prune(c, timedelta(days=2))
    j = series(c, start, start + timedelta(minutes=59))
    assert (j["resolution"], j["items"]) == ("raw", [])


def test_a_bucket_ending_on_the_first_raw_reading_counts_as_pruned(c: TestClient) -> None:
    # The cutoff falls on the hour: the reading at half past before it is pruned, the one on
    # the hour is kept, and the bucket before it ends exactly there.
    start = T0 - timedelta(days=2, hours=1)
    report(c, ID["greenhouse_th"], {"temperature": 1.0}, at=start + HOUR / 2)
    report(c, ID["greenhouse_th"], {"temperature": 2.0}, at=start + HOUR)
    roll_up_and_prune(c, timedelta(days=2))
    assert series(c, start, start + HOUR, resolution="raw")["items"] == []
    j = series(c, start, start + timedelta(days=1))
    assert j["resolution"] == "hour"
    assert buckets(j) == [(at(start), 1), (at(start + HOUR), 1)]
