# SPDX-License-Identifier: Apache-2.0
"""The site's default preferences and how the installed app presents itself
(docs/specs/site-settings.md)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.push import generate_vapid_pem
from sensable.storage.tables import audit_log, kv

from .conftest import HeaderVerifier, site_config
from .transports import ID, TRANSPORTS, devices, report

H = {"X-Requested-With": "sensable", "Origin": "https://sensable.test"}
URL = "/api/v1/site/settings"
ADMIN = "admin@example.com"
VIEWER = "viewer@example.com"
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)

BUILT_IN = {
    "push": {"enabled": True, "min_severity": "warning", "resolved": True, "sticky_critical": True},
    "display": {"theme": "system", "clock": None, "range_hours": 24},
}
BRANDING = {"description": "Sensor monitoring and alerts", "theme_color": "#0f1416"}
# The areas with their own switches (site-area.md, units-retention.md), as the file sets them.
SITE = {
    "site": {
        "name": "Test Site",
        "timezone": "America/Chicago",
        "latitude": None,
        "longitude": None,
    },
    "site_source": "config",
    "units": {"temperature": "celsius"},
    "retention": {"raw_messages": "30d", "readings": "365d"},
    "units_retention_source": "config",
    "icons": {
        "source": "built-in",
        "urls": {
            "icon_192": "/icons/icon-192.png",
            "icon_512": "/icons/icon-512.png",
            "maskable_512": "/icons/icon-maskable-512.png",
            "apple_180": "/icons/apple-touch-icon.png",
        },
    },
}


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
        devices(c)
        yield c


@pytest.fixture
def c(settings: Settings) -> Iterator[TestClient]:
    with stack(settings) as client:
        yield client


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def patch(c: TestClient, body: Any, user: str = ADMIN) -> Any:
    return c.patch(URL, json=body, headers={**H, "X-Test-User": user})


def ok(c: TestClient, body: Any) -> dict[str, Any]:
    r = patch(c, body)
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def prefs(c: TestClient, user: str = ADMIN) -> dict[str, Any]:
    r = c.get("/api/v1/me", headers={"X-Test-User": user})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()["prefs"]
    return out


def stored(c: TestClient, user: str = ADMIN) -> dict[str, Any]:
    row = c.portal.call(svc(c).storage.ensure_user, user, None)  # type: ignore[union-attr]
    out: dict[str, Any] = row["prefs"]
    return out


def audits(c: TestClient) -> list[tuple[str, str, str | None, Any]]:
    async def rows() -> list[tuple[str, str, str | None, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            res = await conn.execute(
                select(audit_log)
                .where(audit_log.c.action.like("site_settings.%"))
                .order_by(audit_log.c.id)
            )
            return [(r.actor, r.action, r.target, r.detail) for r in res]

    return c.portal.call(rows)  # type: ignore[union-attr,no-any-return]


def kv_rows(c: TestClient) -> dict[str, Any]:
    async def rows() -> dict[str, Any]:
        async with svc(c).storage.engine.connect() as conn:
            res = await conn.execute(select(kv).where(kv.c.key.in_(["user_defaults", "branding"])))
            return {r.key: r.value for r in res}

    return c.portal.call(rows)  # type: ignore[union-attr,no-any-return]


def published(c: TestClient) -> list[str]:
    sent: list[str] = []
    bus = svc(c).bus
    real = bus.publish

    def spy(event: str, data: dict[str, Any]) -> None:
        sent.append(event)
        real(event, data)

    bus.publish = spy
    return sent


def full(p: dict[str, Any]) -> dict[str, Any]:
    """``p`` as `GET /me` answers it: with the keys that have no site default."""
    return {
        "units": None,
        "push": {**p["push"], "muted_rules": [], "muted_locations": []},
        "display": dict(p["display"]),
    }


# ---------------------------------------------------------------- what a user gets
def test_with_nothing_stored_the_built_in_values_apply(c: TestClient) -> None:
    assert c.get(URL).json() == {"user_defaults": BUILT_IN, "branding": BRANDING, **SITE}
    assert prefs(c) == full(BUILT_IN)
    assert kv_rows(c) == {}


def test_a_site_default_reaches_a_user_who_has_not_saved_that_key(c: TestClient) -> None:
    r = c.patch("/api/v1/me/preferences", json={"display": {"theme": "light"}}, headers=H)
    assert r.status_code == 200, r.text
    ok(c, {"user_defaults": {"display": {"theme": "dark", "range_hours": 168}}})
    mine = prefs(c)
    assert mine["display"] == {"theme": "light", "clock": None, "range_hours": 168}
    theirs = prefs(c, VIEWER)
    assert theirs["display"] == {"theme": "dark", "clock": None, "range_hours": 168}


def test_patch_and_put_store_only_the_keys_sent(c: TestClient) -> None:
    r = c.patch("/api/v1/me/preferences", json={"display": {"theme": "dark"}}, headers=H)
    assert r.status_code == 200, r.text
    assert stored(c) == {"display": {"theme": "dark"}}
    ok(c, {"user_defaults": {"push": {"min_severity": "critical"}}})
    assert r.json()["push"]["min_severity"] == "warning"  # answered before the change
    assert prefs(c)["push"]["min_severity"] == "critical"

    r = c.put("/api/v1/me/preferences", json={"push": {"resolved": False}}, headers=H)
    assert r.status_code == 200, r.text
    assert stored(c) == {"push": {"resolved": False}}
    assert r.json() == prefs(c)
    assert r.json()["push"]["min_severity"] == "critical"
    assert r.json()["display"]["theme"] == "system"


def _pushes(settings: Settings, defaults: dict[str, Any], own: dict[str, Any]) -> int:
    """How many pushes the admin gets when the warning greenhouse rule fires, with the site's
    ``defaults`` and the admin's ``own`` saved preferences."""
    with stack(settings) as c:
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
        user = c.portal.call(svc(c).storage.ensure_user, ADMIN, None)  # type: ignore[union-attr]
        c.portal.call(  # type: ignore[union-attr]
            svc(c).storage.add_push_subscription,
            user["id"],
            "https://push.example.net/a",
            "p",
            "a",
            "UA",
        )
        if defaults:
            ok(c, {"user_defaults": defaults})
        if own:
            r = c.patch("/api/v1/me/preferences", json=own, headers=H)
            assert r.status_code == 200, r.text

        def temp(v: float, at: datetime) -> None:
            report(c, ID["greenhouse_th"], {"temperature": v}, at=at)

        temp(3.0, T0)
        c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=11))  # type: ignore[union-attr]
        return len([m for m in sent if m["kind"] == "fired"])


CRITICAL = {"push": {"min_severity": "critical"}}


@pytest.mark.parametrize(
    ("defaults", "own", "n"),
    [
        ({}, {}, 1),
        (CRITICAL, {}, 0),
        (CRITICAL, {"push": {"min_severity": "warning"}}, 1),
        ({"push": {"enabled": False}}, {}, 0),
    ],
)
def test_push_delivery_uses_the_site_default_unless_the_user_saved_their_own(
    settings: Settings, defaults: dict[str, Any], own: dict[str, Any], n: int
) -> None:
    assert _pushes(settings, defaults, own) == n


# ---------------------------------------------------------------- the admin routes
def test_a_patch_stores_audits_each_changed_key_and_publishes_once(c: TestClient) -> None:
    sent = published(c)
    out = ok(
        c,
        {
            "user_defaults": {"push": {"min_severity": "info", "resolved": True}},
            "branding": {"description": "Greenhouse watch", "theme_color": "#1A2B3C"},
        },
    )
    want_defaults = {**BUILT_IN, "push": {**BUILT_IN["push"], "min_severity": "info"}}
    want_branding = {"description": "Greenhouse watch", "theme_color": "#1a2b3c"}
    assert out == {"user_defaults": want_defaults, "branding": want_branding, **SITE}
    assert c.get(URL).json() == out
    assert kv_rows(c) == {"user_defaults": want_defaults, "branding": want_branding}
    assert audits(c) == [
        (ADMIN, "site_settings.update", "user_defaults.push.min_severity", {"value": "info"}),
        (ADMIN, "site_settings.update", "branding.description", {"value": "Greenhouse watch"}),
        (ADMIN, "site_settings.update", "branding.theme_color", {"value": "#1a2b3c"}),
    ]
    assert sent.count("site") == 1


def test_the_default_clock_goes_back_to_the_browsers_with_null(c: TestClient) -> None:
    ok(c, {"user_defaults": {"display": {"clock": "24h"}}})
    assert prefs(c)["display"]["clock"] == "24h"
    out = ok(c, {"user_defaults": {"display": {"clock": None}}})
    assert out["user_defaults"]["display"]["clock"] is None
    assert prefs(c)["display"]["clock"] is None
    assert [a[2] for a in audits(c)] == ["user_defaults.display.clock"] * 2


def test_the_published_schema_allows_null_only_for_the_clock(c: TestClient) -> None:
    schemas = c.get("/api/v1/openapi.json").json()["components"]["schemas"]
    nullable = {
        f"{name}.{key}"
        for name in (
            "SiteSettingsIn",
            "UserDefaultsIn",
            "PushDefaultsIn",
            "DisplayDefaultsIn",
            "BrandingIn",
        )
        for key, prop in schemas[name]["properties"].items()
        if {"type": "null"} in prop.get("anyOf", [])
    }
    assert nullable == {"DisplayDefaultsIn.clock"}
    branding = schemas["BrandingIn"]["properties"]
    assert branding["theme_color"]["pattern"] == "^#[0-9a-fA-F]{6}$"
    assert (branding["description"]["minLength"], branding["description"]["maxLength"]) == (1, 200)


def test_a_patch_of_values_in_force_writes_and_publishes_nothing(c: TestClient) -> None:
    sent = published(c)
    out = ok(c, {"user_defaults": {"display": {"theme": "system"}}, "branding": BRANDING})
    assert out == {"user_defaults": BUILT_IN, "branding": BRANDING, **SITE}
    assert ok(c, {"branding": {"theme_color": "#0F1416"}})["branding"] == BRANDING
    assert kv_rows(c) == {}
    assert audits(c) == []
    assert sent == []


def test_two_concurrent_patches_of_different_keys_both_apply(c: TestClient) -> None:
    site = svc(c).site_settings

    async def both() -> None:
        await asyncio.gather(
            site.update(ADMIN, {"user_defaults": {"display": {"theme": "dark"}}}),
            site.update(ADMIN, {"user_defaults": {"push": {"resolved": False}}}),
        )

    c.portal.call(both)  # type: ignore[union-attr]
    got = c.get(URL).json()["user_defaults"]
    assert got["display"]["theme"] == "dark"
    assert got["push"]["resolved"] is False


def test_a_change_takes_effect_with_no_restart_and_survives_one(settings: Settings) -> None:
    with stack(settings) as c:
        ok(c, {"user_defaults": {"display": {"clock": "24h"}}, "branding": {"description": "Ours"}})
        assert prefs(c, VIEWER)["display"]["clock"] == "24h"
    with stack(settings) as c:
        assert prefs(c, VIEWER)["display"]["clock"] == "24h"
        assert c.get("/manifest.webmanifest").json()["description"] == "Ours"


# ---------------------------------------------------------------- the manifest
def _manifest_is_served(c: TestClient, name: str, description: str, color: str) -> None:
    r = c.get("/manifest.webmanifest", headers={"X-Test-User": ""})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/manifest+json")
    assert r.headers["cache-control"] == "no-cache"
    assert r.json() == {
        "id": "/",
        "name": name,
        "short_name": name,
        "description": description,
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#0f1416",
        "theme_color": color,
        "icons": [
            {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {
                "src": "/icons/icon-maskable-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }


def test_the_manifest_answers_the_site_name_and_the_values_in_force(c: TestClient) -> None:
    name = c.get("/api/v1/site").json()["name"]
    _manifest_is_served(c, name, BRANDING["description"], "#0f1416")
    ok(c, {"branding": {"description": "Greenhouse watch", "theme_color": "#224466"}})
    _manifest_is_served(c, name, "Greenhouse watch", "#224466")


def test_the_manifest_is_served_over_a_built_one(settings: Settings, tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html><title>sensable</title>")
    (tmp_path / "manifest.webmanifest").write_text(json.dumps({"name": "stale"}))
    with stack(settings.model_copy(update={"static_dir": tmp_path})) as c:
        name = c.get("/api/v1/site").json()["name"]
        _manifest_is_served(c, name, BRANDING["description"], "#0f1416")


def test_the_page_shell_carries_the_default_description() -> None:
    """web/index.html's description meta tag shows until the app applies the branding in force,
    so it says what BRANDING says (readme-presentation.md criterion 3). Read as text: the
    property is the file's content."""
    from sensable.site_settings import BRANDING as DEFAULT

    page = (Path(__file__).parents[2] / "web" / "index.html").read_text()
    tag = f'<meta name="description" content="{DEFAULT["description"]}" />'
    assert page.count('<meta name="description"') == 1
    assert tag in page


def test_get_site_answers_the_branding(c: TestClient) -> None:
    assert c.get("/api/v1/site").json()["branding"] == BRANDING
    ok(c, {"branding": {"theme_color": "#abcdef"}})
    assert c.get("/api/v1/site").json()["branding"]["theme_color"] == "#abcdef"


# ---------------------------------------------------------------- refusals
def _nothing_written(c: TestClient) -> None:
    assert kv_rows(c) == {}
    assert audits(c) == []
    assert c.get(URL).json() == {"user_defaults": BUILT_IN, "branding": BRANDING, **SITE}


@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_only_an_admin_may_read_or_change_the_settings(c: TestClient, user: str) -> None:
    assert c.get(URL, headers={"X-Test-User": user}).status_code == 403
    r = patch(c, {"branding": {"description": "Theirs"}}, user)
    assert r.status_code == 403
    _nothing_written(c)


def test_a_patch_needs_the_csrf_header(c: TestClient) -> None:
    r = c.patch(URL, json={"branding": {"description": "Theirs"}})
    assert r.status_code == 403
    assert r.json()["detail"] == "CSRF check failed"
    _nothing_written(c)


@pytest.mark.parametrize(
    "body",
    [
        {"user_defaults": {"push": {"muted_rules": ["x"]}}},
        {"user_defaults": {"push": {"muted_locations": ["x"]}}},
        {"user_defaults": {"units": "fahrenheit"}},
        {"user_defaults": {"display": {"font": "big"}}},
        {"other": {}},
        {"user_defaults": {"push": {"min_severity": "loud"}}},
        {"user_defaults": {"display": {"theme": "sepia"}}},
        {"user_defaults": {"display": {"range_hours": 48}}},
        {"user_defaults": {"push": {"sticky_critical": "yes"}}},
        {"user_defaults": {"push": {"enabled": None}}},
        {"user_defaults": {"display": {"theme": None}}},
        {"user_defaults": None},
        {"branding": {"theme_color": "0f1416"}},
        {"branding": {"theme_color": "#0f141"}},
        {"branding": {"theme_color": "#0f1416 "}},
        {"branding": {"theme_color": "red"}},
        {"branding": {"theme_color": None}},
        {"branding": {"description": ""}},
        {"branding": {"description": "x" * 201}},
        {"branding": {"description": "two\nlines"}},
        {"branding": {"description": "tab\there"}},
        {"branding": {"description": "right\u202eto left"}},
        {"branding": {"description": "zero\u200bwidth"}},
        {"branding": {"description": "line\u2028separator"}},
        {"branding": {"description": "para\u2029separator"}},
        {"branding": {"description": None}},
    ],
)
def test_a_value_out_of_shape_is_422_and_writes_nothing(c: TestClient, body: Any) -> None:
    r = patch(c, body)
    assert r.status_code == 422, r.text
    _nothing_written(c)


def test_a_description_of_200_characters_with_accents_is_accepted(c: TestClient) -> None:
    text = "Serre à côté du jardin, " + "é" * 176
    assert len(text) == 200
    assert ok(c, {"branding": {"description": text}})["branding"]["description"] == text
