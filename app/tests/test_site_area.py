# SPDX-License-Identifier: Apache-2.0
"""The site name, time zone and location move into Sensable behind the `site` switch
(docs/specs/site-area.md, docs/specs/scheduled-events.md Behavior 1)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import shutil
import zoneinfo
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from sensable import config
from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.push import generate_vapid_pem
from sensable.setup import Plan
from sensable.storage.tables import audit_log, kv

from .conftest import FIXTURES, HeaderVerifier, site_config
from .transports import TRANSPORTS

H = {"X-Requested-With": "sensable", "Origin": "https://sensable.test"}
URL = "/api/v1/site/settings"
IMPORT = "/api/v1/site/import"
ADMIN = "admin@example.com"
FILE = {"name": "Test Site", "timezone": "America/Chicago"}
NOWHERE = {"latitude": None, "longitude": None}
ANSWER = {**FILE, **NOWHERE}  # the site's values as the routes answer them
HERE = {"latitude": 41.0, "longitude": -88.0}  # made up
REFUSED_ZONES = [
    "Factory",
    "localtime",
    "posixrules",
    "GMT",
    "posix/Europe/Paris",
    "America",
    "Etc/GMT+13",
]


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(
        settings,
        cfg or site_config(),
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
                select(audit_log)
                .where(audit_log.c.action.in_(["site.import", "site_settings.update"]))
                .order_by(audit_log.c.id)
            )
            return [(r.actor, r.action, r.target, r.detail) for r in res]

    return c.portal.call(rows)  # type: ignore[union-attr,no-any-return]


def kv_rows(c: TestClient) -> dict[str, Any]:
    """The stored settings rows, but the schedule basis the automation engine keeps."""

    async def rows() -> dict[str, Any]:
        async with svc(c).storage.engine.connect() as conn:
            res = await conn.execute(select(kv).where(kv.c.key != "schedule.basis"))
            return {r.key: r.value for r in res}

    return c.portal.call(rows)  # type: ignore[union-attr,no-any-return]


def in_force(c: TestClient) -> dict[str, str]:
    site = c.get("/api/v1/site").json()
    return {"name": site["name"], "timezone": site["timezone"]}


def notification_title(c: TestClient) -> str:
    """The title of the test notification sent to the admin's one subscription."""
    n = svc(c).notifier
    n.private_pem = generate_vapid_pem()
    sent: list[dict[str, Any]] = []

    async def fake_send(sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal") -> bool:
        sent.append(msg)
        return True

    n.send = fake_send
    c.get("/api/v1/me")
    user = c.portal.call(svc(c).storage.ensure_user, ADMIN, None)  # type: ignore[union-attr]
    sub = c.portal.call(  # type: ignore[union-attr]
        svc(c).storage.add_push_subscription,
        user["id"],
        "https://push.example.net/a",
        "p",
        "a",
        "UA",
    )
    r = c.post(f"/api/v1/me/push-subscriptions/{sub['id']}/test", headers=H)
    assert r.status_code == 202, r.text
    title: str = sent[-1]["title"]
    return title


# ---------------------------------------------------------------- before the switch
def test_before_the_switch_the_file_decides(c: TestClient) -> None:
    assert in_force(c) == FILE
    body = c.get(URL).json()
    assert body["site"] == ANSWER
    assert body["site_source"] == "config"
    assert c.get(IMPORT).json() == ANSWER
    assert audits(c) == []


@pytest.mark.parametrize(
    "body",
    [
        {"site": {"name": "Ours"}},
        {"site": {}},
        {"site": {"timezone": "UTC"}, "branding": {"description": "Ours"}},
    ],
)
def test_a_patch_holding_site_before_the_switch_is_409_and_writes_nothing(
    c: TestClient, body: dict[str, Any]
) -> None:
    r = patch(c, body)
    assert r.status_code == 409, r.text
    assert audits(c) == []
    assert kv_rows(c) == {}
    assert in_force(c) == FILE
    assert c.get(URL).json()["branding"]["description"] != "Ours"


def test_an_invalid_body_is_422_even_before_the_switch(c: TestClient) -> None:
    assert patch(c, {"site": {"name": ""}}).status_code == 422


# ---------------------------------------------------------------- the switch
def test_the_switch_copies_the_values_once(c: TestClient) -> None:
    sent = published(c)
    r = switch(c)
    assert r.status_code == 200, r.text
    assert r.json() == ANSWER
    assert sent == ["site"]
    assert audits(c) == [(ADMIN, "site.import", None, ANSWER)]
    body = c.get(URL).json()
    assert body["site"] == ANSWER
    assert body["site_source"] == "database"
    assert switch(c).status_code == 409
    assert c.get(IMPORT).status_code == 409
    assert len(audits(c)) == 1


def test_concurrent_switches_copy_once(c: TestClient) -> None:
    site = svc(c).site_settings

    async def both() -> list[Any]:
        return await asyncio.gather(
            site.import_(ADMIN), site.import_(ADMIN), return_exceptions=True
        )

    got = c.portal.call(both)  # type: ignore[union-attr]
    refused = [g for g in got if isinstance(g, Exception)]
    assert len(refused) == 1 and getattr(refused[0], "status", None) == 409
    assert [a[1] for a in audits(c)] == ["site.import"]


def _without_site() -> SiteConfig:
    cfg = site_config()
    cfg.__pydantic_fields_set__.discard("site")
    return cfg


def test_after_the_switch_the_file_is_ignored(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
    changed = site_config(site={"name": "Renamed in the file", "timezone": "Europe/Paris"})
    with caplog.at_level(logging.WARNING), stack(settings, changed) as c:
        assert in_force(c) == FILE
        assert c.get("/manifest.webmanifest").json()["name"] == FILE["name"]
    warned = [r.getMessage() for r in caplog.records if "site-area.md" in r.getMessage()]
    assert any("config/sensable.yaml" in m and "site" in m for m in warned), warned


def test_no_warning_when_the_file_has_no_site_section(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
    with caplog.at_level(logging.WARNING), stack(settings, _without_site()):
        pass
    assert not [r for r in caplog.records if "site-area.md" in r.getMessage()]


# ---------------------------------------------------------------- changing
def test_a_patch_changes_each_key_with_no_restart(c: TestClient) -> None:
    assert switch(c).status_code == 200
    sent = published(c)
    r = patch(c, {"site": {"name": "Greenhouse", "timezone": "Europe/Paris"}})
    assert r.status_code == 200, r.text
    want = {"name": "Greenhouse", "timezone": "Europe/Paris"}
    assert r.json()["site"] == {**want, **NOWHERE}
    assert sent.count("site") == 1
    assert in_force(c) == want
    assert c.get("/manifest.webmanifest").json()["name"] == "Greenhouse"
    assert notification_title(c) == "Greenhouse: test notification"
    assert audits(c)[1:] == [
        (ADMIN, "site_settings.update", "site.name", {"value": "Greenhouse"}),
        (ADMIN, "site_settings.update", "site.timezone", {"value": "Europe/Paris"}),
    ]
    r = patch(c, {"site": {"name": "Greenhouse", "timezone": "UTC"}})
    assert r.status_code == 200, r.text
    assert audits(c)[3:] == [(ADMIN, "site_settings.update", "site.timezone", {"value": "UTC"})]


def test_an_empty_site_after_the_switch_changes_nothing(c: TestClient) -> None:
    assert switch(c).status_code == 200
    sent = published(c)
    assert patch(c, {"site": {}}).status_code == 200
    assert sent == []
    assert len(audits(c)) == 1


def test_a_change_survives_a_restart(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert patch(c, {"site": {"name": "Greenhouse"}}).status_code == 200
    with stack(settings) as c:
        assert in_force(c) == {"name": "Greenhouse", "timezone": "America/Chicago"}


def test_a_name_holding_markup_comes_back_as_the_same_string(c: TestClient) -> None:
    assert switch(c).status_code == 200
    name = '<img src=x onerror="alert(1)"> & </title>'
    assert patch(c, {"site": {"name": name}}).status_code == 200
    assert c.get("/manifest.webmanifest").json()["name"] == name
    assert in_force(c)["name"] == name


# ---------------------------------------------------------------- refusals
@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_only_an_admin_may_preview_or_switch(c: TestClient, user: str) -> None:
    assert c.get(IMPORT, headers={"X-Test-User": user}).status_code == 403
    assert switch(c, user).status_code == 403
    assert audits(c) == []
    assert c.get(URL).json()["site_source"] == "config"


def test_the_switch_needs_the_csrf_header(c: TestClient) -> None:
    r = c.post(IMPORT)
    assert r.status_code == 403
    assert r.json()["detail"] == "CSRF check failed"
    assert audits(c) == []
    assert c.get(URL).json()["site_source"] == "config"


@pytest.mark.parametrize(
    "site",
    [
        {"name": ""},
        {"name": "x" * 101},
        {"name": "two\nlines"},
        {"name": "tab\there"},
        {"name": "right\u202eto left"},
        {"name": "zero\u200bwidth"},
        {"name": "line\u2028separator"},
        {"name": "para\u2029separator"},
        {"name": None},
        {"name": 5},
        {"timezone": None},
        {"timezone": 5},
        {"colour": "red"},
        None,
        *({"timezone": z} for z in REFUSED_ZONES),
    ],
)
def test_a_site_value_out_of_shape_is_422_and_writes_nothing(c: TestClient, site: Any) -> None:
    assert switch(c).status_code == 200
    r = patch(c, {"site": site})
    assert r.status_code == 422, r.text
    assert len(audits(c)) == 1
    assert in_force(c) == FILE


def test_a_name_of_100_characters_with_accents_is_accepted(c: TestClient) -> None:
    assert switch(c).status_code == 200
    name = "Serre à côté, " + "é" * 86
    assert len(name) == 100
    assert patch(c, {"site": {"name": name}}).status_code == 200
    assert in_force(c)["name"] == name


# ---------------------------------------------------------------- the zone rule
@pytest.fixture
def tzpath() -> Iterator[None]:
    """Each test sets ZoneInfo's search path itself; the cache and path are reset around it."""
    zoneinfo.ZoneInfo.clear_cache()
    yield
    zoneinfo.reset_tzpath()
    zoneinfo.ZoneInfo.clear_cache()


def test_utc_and_every_zone_a_browser_lists_are_accepted_from_the_package(tzpath: None) -> None:
    zoneinfo.reset_tzpath(to=[])
    names = ["UTC", *json.loads((FIXTURES / "intl_timezones.json").read_text())]
    assert len(names) == 419
    refused = []
    for name in names:
        try:
            config.check_timezone(name)
        except ValueError:
            refused.append(name)
    assert refused == []


def test_the_posix_and_right_trees_are_refused(tzpath: None, tmp_path: Path) -> None:
    import tzdata

    paris = Path(tzdata.__file__).parent / "zoneinfo" / "Europe" / "Paris"
    for tree in ("posix", "right"):
        (tmp_path / tree / "Europe").mkdir(parents=True)
        shutil.copy(paris, tmp_path / tree / "Europe" / "Paris")
    zoneinfo.reset_tzpath(to=[str(tmp_path)])
    for name in ("posix/Europe/Paris", "right/Europe/Paris"):
        zoneinfo.ZoneInfo(name)
        with pytest.raises(ValueError):
            config.check_timezone(name)


@pytest.mark.parametrize("zone", REFUSED_ZONES)
def test_the_file_refuses_what_the_api_refuses(zone: str) -> None:
    with pytest.raises(ValidationError, match="UTC"):
        site_config(site={"name": "Test Site", "timezone": zone})


def test_setup_no_longer_carries_a_timezone() -> None:
    assert "timezone" not in {f.name for f in dataclasses.fields(Plan)}


# ---------------------------------------------------------------- the location
def located() -> SiteConfig:
    return site_config(site={**FILE, **HERE})


def test_the_file_sets_the_location_and_get_site_says_only_that_there_is_one(
    settings: Settings,
) -> None:
    with stack(settings, located()) as c:
        assert c.get(URL).json()["site"] == {**FILE, **HERE}
        assert c.get(IMPORT).json() == {**FILE, **HERE}
        for user in (ADMIN, "viewer@example.com"):
            site = c.get("/api/v1/site", headers={"X-Test-User": user}).json()
            assert site["has_location"] is True
            assert "latitude" not in json.dumps(site) and "-88" not in json.dumps(site)
    with stack(settings) as c:
        assert c.get("/api/v1/site").json()["has_location"] is False


def test_the_switch_copies_the_location_into_a_row_of_its_own(settings: Settings) -> None:
    with stack(settings, located()) as c:
        r = switch(c)
        assert r.status_code == 200, r.text
        assert r.json() == {**FILE, **HERE}
        assert audits(c) == [(ADMIN, "site.import", None, {**FILE, **HERE})]
        rows = kv_rows(c)
        assert rows["site"] == FILE
        assert rows["site.location"] == HERE


def test_a_location_patch_before_the_switch_is_409(c: TestClient) -> None:
    assert patch(c, {"site": HERE}).status_code == 409
    assert kv_rows(c) == {}


def test_a_patch_sets_changes_and_clears_the_location(settings: Settings) -> None:
    with stack(settings) as c:
        assert switch(c).status_code == 200
        sent = published(c)
        r = patch(c, {"site": HERE})
        assert r.status_code == 200, r.text
        assert r.json()["site"] == {**FILE, **HERE}
        assert sent == ["site"]
        assert audits(c)[1:] == [
            (ADMIN, "site_settings.update", "site.latitude", {"value": 41.0}),
            (ADMIN, "site_settings.update", "site.longitude", {"value": -88.0}),
        ]
        assert kv_rows(c)["site.location"] == HERE
        assert kv_rows(c)["site"] == FILE
        assert c.get("/api/v1/site").json()["has_location"] is True
        r = patch(c, {"site": {"latitude": 42.5}})  # one alone, the other set
        assert r.status_code == 200, r.text
        assert audits(c)[3:] == [(ADMIN, "site_settings.update", "site.latitude", {"value": 42.5})]
    with stack(settings) as c:
        assert c.get(URL).json()["site"] == {**FILE, "latitude": 42.5, "longitude": -88.0}
        r = patch(c, {"site": NOWHERE})
        assert r.status_code == 200, r.text
        assert r.json()["site"] == ANSWER
        assert "site.location" not in kv_rows(c)
        assert c.get("/api/v1/site").json()["has_location"] is False


@pytest.mark.parametrize(
    "site",
    [
        {"latitude": 41.0},
        {"longitude": -88.0},
        {"latitude": 91.0, "longitude": 0.0},
        {"latitude": -90.5, "longitude": 0.0},
        {"latitude": 0.0, "longitude": 180.5},
        {"latitude": 0.0, "longitude": -181.0},
        {"latitude": "41", "longitude": -88.0},
        {"latitude": True, "longitude": -88.0},
        {"latitude": 41.0, "longitude": None},
    ],
    ids=[
        "latitude-alone",
        "longitude-alone",
        "latitude-over-90",
        "latitude-under-90",
        "longitude-over-180",
        "longitude-under-180",
        "a-string",
        "a-boolean",
        "one-null",
    ],
)
def test_a_location_out_of_shape_is_422_and_writes_nothing(c: TestClient, site: Any) -> None:
    assert switch(c).status_code == 200
    r = patch(c, {"site": site})
    assert r.status_code == 422, r.text
    assert len(audits(c)) == 1
    assert "site.location" not in kv_rows(c)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_a_location_that_is_not_finite_is_422(c: TestClient, value: str) -> None:
    assert switch(c).status_code == 200
    body = '{"site": {"latitude": ' + value + ', "longitude": 0}}'
    r = c.patch(URL, content=body, headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    assert "site.location" not in kv_rows(c)


@pytest.mark.parametrize(
    "site",
    [
        {**FILE, "latitude": 41.0},
        {**FILE, "latitude": 91.0, "longitude": 0.0},
        {**FILE, "latitude": 0.0, "longitude": 181.0},
        {**FILE, "latitude": float("nan"), "longitude": 0.0},
        {**FILE, "latitude": True, "longitude": 0.0},
    ],
)
def test_the_file_refuses_a_location_out_of_shape(site: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        site_config(site=site)


@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_only_an_admin_reads_the_coordinates(settings: Settings, user: str) -> None:
    with stack(settings, located()) as c:
        assert c.get(URL, headers={"X-Test-User": user}).status_code == 403
