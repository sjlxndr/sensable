# SPDX-License-Identifier: Apache-2.0
"""End-to-end: real browser → Pomerium → (mock) OIDC → app, against the simulator.

Run with tests/e2e/run.sh (starts the stack with the test-only mock IdP).
"""

from __future__ import annotations

import os
import subprocess
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright

BASE = "https://zbui.localhost"
IDP = "https://idp.zbui.localhost:9443"
ROOT = Path(__file__).resolve().parents[2]
SHOTS = Path(os.environ.get("E2E_SCREENSHOTS", ROOT / "tests" / "e2e" / "screenshots"))


def sim(*args: str) -> None:
    subprocess.run(
        ["docker", "compose", "exec", "-T", "simulator", "zbsim", "ctl", *args],
        cwd=ROOT,
        check=True,
    )


@pytest.fixture(scope="session")
def browser() -> Browser:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        yield b
        b.close()


def login(browser: Browser, email: str, **ctx: object) -> Page:
    page = browser.new_context(**ctx).new_page()
    page.goto(f"{IDP}/_test/set-email?email={email}")
    page.goto(BASE + "/")
    return page


def test_login_dashboard_and_live_updates(browser: Browser) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    page = login(
        browser,
        "you@example.com",
        viewport={"width": 390, "height": 844},
        device_scale_factor=2,
        is_mobile=True,
        has_touch=True,
    )
    expect(page).to_have_url(f"{BASE}/")
    try:
        expect(page.get_by_role("heading", name="Greenhouse", exact=True)).to_be_visible(
            timeout=20000
        )
    except AssertionError:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=SHOTS / "failure.png", full_page=True)
        print(page.inner_text("main"))
        raise
    expect(page.get_by_text("Greenhouse sensor")).to_be_visible()
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=10000)
    me = page.evaluate(
        "fetch('/api/v1/me',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    assert me["email"] == "you@example.com" and me["roles"] == ["admin"]
    page.screenshot(path=SHOTS / "dashboard-mobile.png", full_page=True)

    # Fault injection → alert banner (offline fires immediately).
    sim("offline", "greenhouse_plug")
    expect(page.get_by_text("active alert")).to_be_visible(timeout=15000)
    expect(page.get_by_text("Offline", exact=True).first).to_be_visible()
    page.screenshot(path=SHOTS / "dashboard-alert-mobile.png", full_page=True)
    sim("online", "greenhouse_plug")

    page.get_by_text("Greenhouse sensor").click()
    expect(page.get_by_role("heading", name="History")).to_be_visible()
    expect(page.locator(".uplot").first).to_be_visible(timeout=10000)
    page.screenshot(path=SHOTS / "device-mobile.png", full_page=True)


def test_device_page_loads_each_series_once(browser: Browser) -> None:
    # Opening the stream resyncs the device list right after the page's first load; charts and
    # panels must not fetch again for devices whose requests are unchanged. The example config's
    # Heater panel compares against outdoor_th, so no two charts request the same path.
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url))
    page.goto(f"{BASE}/devices/{plug}")
    expect(page.get_by_role("heading", name="Heater", exact=True)).to_be_visible(timeout=10000)
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=10000)
    page.wait_for_timeout(3000)
    assert sum(urlsplit(u).path == "/api/v1/devices" for u in urls) == 2, urls
    paths = Counter(urlsplit(u).path for u in urls if "/readings" in u or "/panels/" in u)
    assert any("/readings" in p for p in paths) and any("/cycles" in p for p in paths), paths
    assert all(n == 1 for n in paths.values()), paths


def check_rename_form(page: Page, base: str) -> None:
    """ADR-0016 criterion 11: focus moves into the form and back, errors are announced.

    Leaves the device's name unchanged: the only submit is a name zbui refuses with 422.
    """
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    th = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_th")
    page.goto(f"{base}/devices/{th}")
    opener = page.get_by_role("button", name="Rename", exact=True)
    opener.click()
    field = page.get_by_label("New name")
    expect(field).to_be_focused()
    expect(field).to_have_value("greenhouse_th")
    expect(page.get_by_text("devices.greenhouse_th", exact=True)).to_be_visible()
    field.fill("bridge")
    page.get_by_role("button", name="Rename", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("bridge")
    expect(field).to_be_focused()
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(field).to_have_attribute("aria-describedby", "rename-help rename-error")
    page.get_by_role("button", name="Cancel").focus()
    page.keyboard.press("Escape")
    expect(field).to_have_count(0)
    expect(opener).to_be_focused()
    opener.click()
    page.get_by_role("button", name="Cancel").click()
    expect(opener).to_be_focused()


def test_admin_rename_form_focus_and_errors(browser: Browser) -> None:
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    check_rename_form(page, BASE)


def test_pwa_assets_and_service_worker(browser: Browser) -> None:
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Greenhouse sensor")).to_be_visible(timeout=20000)
    manifest = page.evaluate(
        "fetch('/manifest.webmanifest',{credentials:'omit'}).then(r=>r.json())"
    )
    assert manifest["display"] == "standalone" and len(manifest["icons"]) >= 3
    scope = page.evaluate("navigator.serviceWorker.ready.then(r => r.scope)")
    assert scope == f"{BASE}/"


def test_not_on_allowlist_is_denied(browser: Browser) -> None:
    page = login(browser, "stranger@example.com")
    body = page.content().lower()
    assert "403" in body or "forbidden" in body or "access denied" in body
    status = page.evaluate(
        "fetch('/api/v1/site',{headers:{Accept:'application/json'}}).then(r=>r.status)"
    )
    assert status in (401, 403)


def test_api_rejects_forged_identity_header(browser: Browser) -> None:
    # A client-supplied assertion header must not get through: Pomerium replaces it, and the
    # app verifies the signature anyway.
    page = browser.new_context().new_page()
    page.goto(f"{BASE}/manifest.webmanifest")  # public page on the same origin
    status = page.evaluate("""fetch('/api/v1/site', {headers: {Accept: 'application/json',
        'X-Pomerium-Jwt-Assertion': 'eyJhbGciOiJub25lIn0.e30.'}}).then(r => r.status)""")
    assert status == 401
