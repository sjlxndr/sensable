# SPDX-License-Identifier: Apache-2.0
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.transports import installed

from .conftest import REPO, HeaderVerifier, site_config
from .test_commands import catalog, describe
from .transports import ID, TRANSPORTS, devices, report

H = {"X-Requested-With": "sensable"}


def test_security_headers(client: TestClient) -> None:
    r = client.get("/api/v1/site")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["strict-transport-security"].startswith("max-age=")
    assert r.headers["cache-control"] == "no-store"


def test_permissions_policy_lets_the_app_alone_ask_for_location(client: TestClient) -> None:
    # The header is the property (docs/specs/site-location-from-browser.md, criterion 6).
    r = client.get("/api/v1/site")
    assert r.headers["permissions-policy"] == (
        "camera=(), microphone=(), geolocation=(self), payment=(), usb=()"
    )


def test_unauthenticated_and_unlisted(client: TestClient) -> None:
    assert client.get("/api/v1/site", headers={"X-Test-User": ""}).status_code == 401
    r = client.get("/api/v1/site", headers={"X-Test-User": "nobody@example.com"})
    assert r.status_code == 403 and r.json()["title"] == "Forbidden"


def test_csrf(client: TestClient) -> None:
    body = {"units": "fahrenheit"}
    assert client.put("/api/v1/me/preferences", json=body).status_code == 403
    r = client.put(
        "/api/v1/me/preferences", json=body, headers={**H, "Origin": "https://evil.test"}
    )
    assert r.status_code == 403
    r = client.put(
        "/api/v1/me/preferences", json=body, headers={**H, "Origin": "https://sensable.test"}
    )
    assert r.status_code == 200
    assert client.get("/api/v1/me").json()["prefs"]["units"] == "fahrenheit"


def test_devices_and_pagination(client: TestClient) -> None:
    devices(client)
    r = client.get("/api/v1/devices", params={"limit": 2}).json()
    assert len(r["items"]) == 2 and r["next_cursor"]
    r2 = client.get("/api/v1/devices", params={"limit": 2, "cursor": r["next_cursor"]}).json()
    assert len(r2["items"]) == 1 and r2["next_cursor"] is None
    labels = {d["label"] for d in r["items"] + r2["items"]}
    assert labels == {"Greenhouse sensor", "Outdoor", "greenhouse_plug"}
    gh = client.get("/api/v1/devices", params={"location": "greenhouse"}).json()["items"]
    assert {d["friendly_name"] for d in gh} == {"greenhouse_th", "greenhouse_plug"}
    assert client.get("/api/v1/devices/nope").status_code == 404
    assert client.get("/api/v1/devices", params={"cursor": "!!"}).status_code == 400


def test_readings_validation(client: TestClient) -> None:
    devices(client)
    url = "/api/v1/devices/greenhouse_th/properties/temperature/readings"
    assert client.get(url, params={"from": "2026-01-02T00:00:00"}).status_code == 422
    r = client.get(url, params={"from": "2026-01-02T00:00:00Z", "to": "2026-01-01T00:00:00Z"})
    assert r.status_code == 422
    r = client.get(url, params={"from": "2025-01-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"})
    assert r.json()["resolution"] == "hour"


def test_auto_answers_hourly_when_a_raw_window_holds_more_than_limit(
    client: TestClient,
) -> None:
    # issue #122: a raw answer of the first `limit` readings would stop short of now.
    devices(client)
    for v in (20.0, 20.5, 21.0, 21.5, 22.0):
        report(client, ID["greenhouse_th"], {"temperature": v})
    url = "/api/v1/devices/greenhouse_th/properties/temperature/readings"
    within = client.get(url, params={"limit": 5}).json()
    assert within["resolution"] == "raw"
    assert [p["value"] for p in within["items"]] == [20.0, 20.5, 21.0, 21.5, 22.0]
    over = client.get(url, params={"limit": 4}).json()
    assert over["resolution"] == "hour"
    assert sum(p["count"] for p in over["items"]) == 5
    assert max(p["max"] for p in over["items"]) == 22.0
    raw = client.get(url, params={"limit": 4, "resolution": "raw"}).json()
    assert raw["resolution"] == "raw"
    assert [p["value"] for p in raw["items"]] == [20.0, 20.5, 21.0, 21.5]


def test_roles_messages_and_control(client: TestClient) -> None:
    devices(client)
    report(client, ID["greenhouse_plug"], {"state": "ON"})
    url = "/api/v1/devices/greenhouse_plug"
    assert client.get(f"{url}/messages").status_code == 200
    assert (
        client.get(f"{url}/messages", headers={"X-Test-User": "viewer@example.com"}).status_code
        == 403
    )
    # control disabled by default
    r = client.post(
        f"{url}/commands",
        json={"property": "state", "value": "OFF"},
        headers={**H, "X-Test-User": "op@example.com"},
    )
    assert r.status_code == 403 and "features.control" in r.json()["detail"]


def test_control_enabled(settings: Settings) -> None:
    from sensable.api.app import create_app

    cfg = site_config(features={"control": True})
    app = create_app(
        settings, cfg, verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        describe(c, catalog())
        sent = []

        async def fake_write(dev: Any, key: str, value: Any) -> None:
            sent.append((dev.friendly_name, {key: value}))

        c.app.state.svc.transports.running("bench").write = fake_write  # type: ignore[attr-defined]
        url = "/api/v1/devices/greenhouse_plug/commands"
        viewer = {**H, "X-Test-User": "viewer@example.com"}
        op = {**H, "X-Test-User": "op@example.com"}
        assert (
            c.post(url, json={"property": "state", "value": "OFF"}, headers=viewer).status_code
            == 403
        )
        assert c.post(url, json={"property": "power", "value": 3}, headers=op).status_code == 422
        assert (
            c.post(url, json={"property": "state", "value": "MAYBE"}, headers=op).status_code == 422
        )
        assert (
            c.post(url, json={"property": "led_brightness", "value": 101}, headers=op).status_code
            == 422
        )
        r = c.post(url, json={"property": "state", "value": "OFF"}, headers=op)
        assert r.status_code == 202 and sent == [("greenhouse_plug", {"state": "OFF"})]


def test_push_subscription_requires_vapid(client: TestClient) -> None:
    sub = {"endpoint": "https://push.example.net/x", "keys": {"p256dh": "p", "auth": "a"}}
    r = client.post("/api/v1/me/push-subscriptions", json=sub, headers=H)
    assert r.status_code == 409


def test_health(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
    r = client.get("/readyz")
    assert r.status_code == 503 and r.json()["checks"] == {"database": True, "mqtt": False}
    assert client.get("/metrics").status_code == 200


def test_api_docs_off_by_default(client: TestClient) -> None:
    assert client.get("/api/v1/docs").status_code == 404
    assert client.get("/api/v1/openapi.json").status_code == 200


def test_api_docs_in_dev(settings: Settings) -> None:
    from sensable.api.app import create_app

    dev = settings.model_copy(update={"api_docs_enabled": True})
    app = create_app(
        dev, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        r = c.get("/api/v1/docs")
        assert r.status_code == 200
        assert "SwaggerUIBundle" in r.text and "/api/v1/openapi.json" in r.text
        # Pinned, with the SRI hashes docs/specs/hardening-items.md records.
        cdn = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
        js_sri = "sha384-fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+"
        css_sri = "sha384-z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc"
        assert (
            f'src="{cdn}/swagger-ui-bundle.js" integrity="{js_sri}" crossorigin="anonymous"'
            in r.text
        )
        assert (
            f'href="{cdn}/swagger-ui.css" integrity="{css_sri}" crossorigin="anonymous"' in r.text
        )
        csp = r.headers["content-security-policy"]
        assert f"script-src 'self' 'unsafe-inline' {cdn}/swagger-ui-bundle.js;" in csp
        assert f"style-src 'self' {cdn}/swagger-ui.css;" in csp
        assert "swagger-ui-dist@5/" not in csp
        assert "frame-ancestors 'none'" in csp
        other = c.get("/api/v1/site").headers["content-security-policy"]
        assert "cdn.jsdelivr.net" not in other and "'unsafe-inline'" not in other


def test_api_docs_refuses_a_page_it_cannot_pin(settings: Settings, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # A Swagger UI page whose asset tag is not there exactly once would go out without its
    # integrity hash; the route raises instead (docs/specs/hardening-items.md).
    from fastapi.responses import HTMLResponse

    import sensable.api.app as api_app

    monkeypatch.setattr(api_app, "get_swagger_ui_html", lambda **_: HTMLResponse("<html></html>"))
    dev = settings.model_copy(update={"api_docs_enabled": True})
    app = create_app(
        dev, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test", raise_server_exceptions=True) as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        with pytest.raises(RuntimeError, match="Swagger UI page has 0 of src="):
            c.get("/api/v1/docs")


def test_openapi_in_sync(settings: Settings) -> None:
    """docs/api/openapi.json must match what the app serves with every installed transport
    enabled, as `make openapi` builds it. Regenerate with `make openapi`."""
    every = settings.model_copy(update={"transports": [t.kind for t in installed()]})
    app = create_app(every, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as client:
        client.headers.update({"X-Test-User": "admin@example.com"})
        spec = client.get("/api/v1/openapi.json").json()
    assert spec["openapi"].startswith("3.1")
    committed = json.loads((REPO / "docs" / "api" / "openapi.json").read_text())
    spec["info"]["version"] = committed["info"]["version"] = "x"
    assert spec == committed, "OpenAPI spec changed: run `make openapi` and commit the result"


def test_concurrent_first_requests_create_one_user(client: TestClient) -> None:
    import asyncio

    svc = client.app.state.svc  # type: ignore[attr-defined]

    async def burst() -> list[dict]:  # type: ignore[type-arg]
        return await asyncio.gather(
            *[svc.storage.ensure_user("new@example.com", "s") for _ in range(8)]
        )

    rows = client.portal.call(burst)
    assert len({r["id"] for r in rows}) == 1
