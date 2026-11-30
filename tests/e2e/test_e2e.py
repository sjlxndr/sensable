# SPDX-License-Identifier: Apache-2.0
"""End-to-end: real browser → Pomerium → (mock) OIDC → app, against the simulator.

Run with tests/e2e/run.sh (starts the stack with the test-only mock IdP).
"""

from __future__ import annotations

import json
import os
import re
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
        # Chromium runs in the stack's `browser` container (compose.e2e.yaml), whose server
        # run.sh publishes on a loopback port. Chromium resolves every *.localhost name to
        # loopback itself, so these rules send the stack's names to their containers on the
        # edge network, keeping the ports setup renders into Pomerium's routes and sign-in
        # redirect.
        rules = ", ".join(
            [
                "MAP zbui.localhost:443 pomerium:443",
                "MAP auth.zbui.localhost:443 pomerium:443",
                "MAP idp.zbui.localhost:9443 mock-idp:9443",
            ]
        )
        launch = {"args": [f"--host-resolver-rules={rules}"]}
        b = p.chromium.connect(
            f"ws://127.0.0.1:{os.environ['ZBUI_E2E_BROWSER_PORT']}/",
            headers={"x-playwright-launch-options": json.dumps(launch)},
        )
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


def test_pages_load_each_series_once(browser: Browser) -> None:
    # Opening the stream resyncs the device list right after the page's first load; charts and
    # panels must not fetch again for devices whose requests are unchanged. The example config's
    # Heater panel, on the greenhouse page, compares against outdoor_th, so no two charts there
    # request the same path.
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url))

    def loaded_once(*, cycles: bool) -> None:
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=10000)
        page.wait_for_timeout(3000)
        assert sum(urlsplit(u).path == "/api/v1/devices" for u in urls) == 2, urls
        paths = Counter(urlsplit(u).path for u in urls if "/readings" in u or "/panels/" in u)
        assert any("/readings" in p for p in paths), paths
        assert any("/cycles" in p for p in paths) == cycles, paths
        assert all(n == 1 for n in paths.values()), paths

    page.goto(f"{BASE}/devices/{plug}")
    expect(page.locator(".uplot").first).to_be_visible(timeout=10000)
    loaded_once(cycles=False)

    urls.clear()
    page.goto(f"{BASE}/locations/greenhouse")
    expect(page.get_by_role("heading", name="Heater", exact=True)).to_be_visible(timeout=10000)
    loaded_once(cycles=True)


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


def test_manage_device_settings(browser: Browser) -> None:
    """docs/specs/location-panels.md criterion 19, from docs/specs/device-settings.md's 23.

    The switch is one-way, so this runs after every test that reads device settings from the
    config, and before test_manage_locations_last. Leaves greenhouse_plug visible and the
    greenhouse with only its Heater panel.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.goto(f"{BASE}/settings")
    section = page.get_by_role("region", name="Device settings")
    section.get_by_role("button", name="Manage device settings in zbui").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("one-way")
    expect(dialog).to_contain_text("1 panel,")
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    dialog.get_by_role("button", name="Switch").click()
    expect(section.get_by_role("status")).to_contain_text("managed in zbui")
    expect(section.get_by_text("No hidden devices.")).to_be_visible()

    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    card = page.locator(f'a[href="/devices/{plug["id"]}"]')

    # The dashboard's greenhouse group: the Heater summary above the cards, a link named by its
    # text, and the heading linking to the greenhouse page.
    page.goto(f"{BASE}/")
    greenhouse = page.get_by_role("region", name="Greenhouse", exact=True)
    summary = greenhouse.get_by_role("link", name=re.compile(r"^Heater: "))
    expect(summary).to_have_text(re.compile(r"^Heater: (on|off|no recent reading)"), timeout=10000)
    expect(card).to_be_visible()
    summary_box, card_box = summary.bounding_box(), card.bounding_box()
    assert summary_box and card_box and summary_box["y"] < card_box["y"]
    greenhouse.get_by_role("link", name="Greenhouse", exact=True).click()
    expect(page).to_have_url(f"{BASE}/locations/greenhouse")
    expect(page.get_by_role("heading", level=1)).to_have_text("Greenhouse")
    expect(page.get_by_role("heading", name="Heater", exact=True)).to_be_visible(timeout=10000)
    # The skip link is a fragment of this page, which the browser follows by focusing main.
    page.get_by_role("link", name="Skip to content").focus()
    page.keyboard.press("Enter")
    expect(page.locator("main#content")).to_be_focused()
    expect(page).to_have_url(f"{BASE}/locations/greenhouse#content")

    page.get_by_role("button", name="Add panel").click()
    title = page.get_by_label("Title")
    expect(title).to_be_focused()
    title.fill("   ")
    page.get_by_role("button", name="Save panel").click()
    expect(page.get_by_role("alert")).to_contain_text("title")
    expect(title).to_be_focused()
    title.fill("Plug power")
    page.get_by_label("Device", exact=True).select_option(plug["id"])
    page.get_by_label("Property", exact=True).select_option("power")
    page.get_by_label("On above").fill("5")
    page.get_by_role("button", name="Save panel").click()
    expect(page.get_by_role("heading", name="Plug power", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Edit Plug power")).to_be_focused()

    up = page.get_by_role("button", name="Move Plug power up")
    expect(up).to_be_enabled()
    up.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("status").filter(has_text="Moved Plug power up")).to_be_visible()
    # At the top its up button is disabled, so focus stays on the panel's down button.
    expect(page.get_by_role("button", name="Move Plug power down")).to_be_focused()
    editor = page.get_by_role("region", name="Edit panels")
    expect(editor.get_by_role("listitem").nth(0)).to_contain_text("Plug power")

    page.get_by_role("button", name="Edit Plug power").click()
    expect(title).to_have_value("Plug power")
    title.fill("Plug watts")
    page.get_by_role("button", name="Save panel").click()
    expect(page.get_by_role("heading", name="Plug watts", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", name="Plug power", exact=True)).to_have_count(0)

    page.get_by_role("button", name="Remove Plug watts").click()
    page.get_by_role("dialog").get_by_role("button", name="Remove").click()
    expect(page.get_by_role("heading", name="Edit panels")).to_be_focused()
    expect(page.get_by_role("heading", name="Plug watts", exact=True)).to_have_count(0)

    page.goto(f"{BASE}/locations/no-such-place")
    expect(page.get_by_role("heading", level=1)).to_have_text("Location not found")

    page.goto(f"{BASE}/devices/{plug['id']}")
    expect(page.get_by_role("heading", name="History")).to_be_visible()
    expect(page.get_by_role("heading", name="Heater", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Add panel")).to_have_count(0)

    page.get_by_role("button", name="Hide device").click()
    page.get_by_role("dialog").get_by_role("button", name="Hide").click()
    expect(page).to_have_url(f"{BASE}/")
    hidden = f"{plug['label']} is hidden"
    expect(page.get_by_role("status").filter(has_text=hidden)).to_be_visible()
    expect(card).to_have_count(0)
    expect(summary).to_have_text("Heater: device unavailable", timeout=10000)
    page.goto(f"{BASE}/locations/greenhouse")
    expect(page.get_by_text("This panel's device is unavailable.")).to_be_visible()

    page.goto(f"{BASE}/settings")
    section.get_by_role("button", name=f"Unhide {plug['label']}").click()
    expect(section.get_by_role("status")).to_contain_text("shown again")
    page.goto(f"{BASE}/")
    expect(card).to_have_count(1)
    page.goto(f"{BASE}/locations/greenhouse")
    expect(page.get_by_role("heading", name="Heater", exact=True)).to_be_visible()


def test_manage_locations_last(browser: Browser) -> None:
    """ADR-0017 criteria 15 and 16. The switch is one-way, so this runs last in the file.

    Puts greenhouse_th back in Greenhouse before it ends, so the dashboard reads as it did.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.goto(f"{BASE}/settings")
    section = page.get_by_role("region", name="Locations")
    expect(section.get_by_text("greenhouse", exact=True)).to_be_visible()
    expect(section.get_by_role("button", name="Delete Greenhouse")).to_have_count(0)

    section.get_by_role("button", name="Manage locations in zbui").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("one-way")
    expect(dialog).to_contain_text("3 locations")
    dialog.get_by_role("button", name="Switch").click()
    expect(section.get_by_role("status")).to_contain_text("Locations are managed in zbui")

    section.get_by_label("New location").fill("Potting shed")
    section.get_by_role("button", name="Add location").click()
    expect(section.get_by_text("potting-shed", exact=True)).to_be_visible()
    up = section.get_by_role("button", name="Move Potting shed up")
    # The new row renders while the add is still reloading the site, with its buttons disabled;
    # focus() does not wait for that, and focusing a disabled button does nothing.
    expect(up).to_be_enabled()
    up.focus()
    page.keyboard.press("Enter")
    expect(section.get_by_role("status")).to_contain_text("Moved Potting shed up")
    expect(up).to_be_focused()
    rows = section.get_by_role("listitem")
    expect(rows.nth(2)).to_contain_text("Potting shed")

    section.get_by_label("New location").fill("\n")
    section.get_by_role("button", name="Add location").click()
    expect(section.get_by_role("alert")).to_be_visible()

    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    th = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_th")
    page.goto(f"{BASE}/devices/{th}")
    select = page.get_by_label("Location")
    select.select_option(label="Potting shed")
    expect(page.get_by_role("status").filter(has_text="Potting shed")).to_be_visible()
    page.goto(f"{BASE}/")
    expect(page.get_by_role("heading", name="Potting shed", exact=True)).to_be_visible()

    page.goto(f"{BASE}/devices/{th}")
    page.get_by_label("Location").select_option(label="Greenhouse")
    expect(page.get_by_role("status").filter(has_text="Greenhouse")).to_be_visible()
    page.goto(f"{BASE}/settings")
    page.get_by_role("button", name="Delete Potting shed").click()
    expect(section.get_by_text("potting-shed", exact=True)).to_have_count(0)
