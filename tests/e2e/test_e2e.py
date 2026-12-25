# SPDX-License-Identifier: Apache-2.0
"""End-to-end: real browser → Pomerium → (mock) OIDC → app, against the simulator.

Run with tests/e2e/run.sh (starts the stack with the test-only mock IdP).
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
import subprocess
import time
import zlib
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote, urlsplit

import pytest
from playwright.sync_api import (
    Browser,
    FloatRect,
    Locator,
    Page,
    Request,
    expect,
    sync_playwright,
)

BASE = "https://sensable.localhost"
IDP = "https://idp.sensable.localhost:9443"
ROOT = Path(__file__).resolve().parents[2]
SHOTS = Path(os.environ.get("E2E_SCREENSHOTS", ROOT / "tests" / "e2e" / "screenshots"))


def sim(*args: str) -> None:
    subprocess.run(
        ["docker", "compose", "exec", "-T", "simulator", "sensable_sim", "ctl", *args],
        cwd=ROOT,
        check=True,
    )


def sensable(*args: str) -> None:
    # Drive the operator CLI on the host against the running e2e stack (standup, cutover).
    r = subprocess.run(["./sensable", *args], cwd=ROOT, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise AssertionError(
            f"./sensable {' '.join(args)} failed ({r.returncode})\n{r.stdout}\n{r.stderr}"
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
                "MAP sensable.localhost:443 pomerium:443",
                "MAP auth.sensable.localhost:443 pomerium:443",
                "MAP idp.sensable.localhost:9443 mock-idp:9443",
            ]
        )
        launch = {"args": [f"--host-resolver-rules={rules}"]}
        b = p.chromium.connect(
            f"ws://127.0.0.1:{os.environ['SENSABLE_E2E_BROWSER_PORT']}/",
            headers={"x-playwright-launch-options": json.dumps(launch)},
        )
        yield b
        b.close()


def login(browser: Browser, email: str, **ctx: object) -> Page:
    page = browser.new_context(**ctx).new_page()
    page.goto(f"{IDP}/_test/set-email?email={email}")
    page.goto(BASE + "/")
    return page


def wait_until(page: Page, script: str, arg: object = None, timeout: float = 20) -> None:
    """Evaluate `script`, an async function, in the page every half second until it returns
    true. `page.wait_for_function` does not poll an async predicate: it returns once the first
    call's Promise settles, whatever its value (#230)."""
    deadline = time.monotonic() + timeout
    while not page.evaluate(script, arg):
        if time.monotonic() > deadline:
            raise AssertionError(f"not true within {timeout} s: {script}")
        page.wait_for_timeout(500)


def site_status(section: Locator) -> Locator:
    """The Site section's own status line; Units and retention, inside it, has its own."""
    return section.locator(":scope > [role=status]")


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
    # The greenhouse has a panel, so the home page draws it in place of the greenhouse's
    # devices (docs/specs/home-panels.md); the porch, with none, shows its device card.
    home_greenhouse = page.get_by_role("region", name="Greenhouse", exact=True)
    expect(home_greenhouse.get_by_role("figure", name="Greenhouse temperatures")).to_be_visible()
    expect(home_greenhouse.get_by_role("heading", name="Greenhouse sensor")).to_have_count(0)
    expect(page.get_by_role("heading", name="Outdoor ambient", level=3)).to_be_visible()
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=10000)
    me = page.evaluate(
        "fetch('/api/v1/me',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    assert me["email"] == "you@example.com" and me["roles"] == ["admin"]
    page.screenshot(path=SHOTS / "dashboard-mobile.png", full_page=True)

    # Fault injection → alert banner (offline fires immediately).
    sim("offline", "greenhouse_plug")
    expect(page.get_by_text("active alert")).to_be_visible(timeout=15000)
    # The plug's card, with its Offline badge, is on the greenhouse page, not the home page.
    expect(page.get_by_text("Device offline (Greenhouse outlet)")).to_be_visible()
    page.screenshot(path=SHOTS / "dashboard-alert-mobile.png", full_page=True)
    sim("online", "greenhouse_plug")

    home_greenhouse.get_by_role("link", name="Greenhouse", exact=True).click()
    page.get_by_role("heading", name="Greenhouse sensor", level=3).click()
    expect(page.get_by_role("heading", name="History")).to_be_visible()
    expect(page.locator(".uplot").first).to_be_visible(timeout=10000)
    page.screenshot(path=SHOTS / "device-mobile.png", full_page=True)


def test_the_simulators_generic_devices_show_on_the_dashboard(browser: Browser) -> None:
    """docs/specs/transports.md, criteria 23 and 53: with the generic transport enabled, the
    simulator's generic devices appear on their first message, without a location."""
    page = login(browser, "you@example.com")
    other = page.get_by_role("region", name="Other devices", exact=True)
    for name in ("Shed sensor", "cellar", "Water tank"):
        expect(other.get_by_role("heading", name=name, level=3)).to_be_visible(timeout=30000)


def test_pages_load_each_series_once(browser: Browser) -> None:
    # Opening the stream resyncs the device list right after the page's first load; charts and
    # panels must not fetch again for devices whose requests are unchanged. A device page draws
    # each property from its own /readings; the greenhouse page draws its chart panel from one
    # /chart and requests no /readings.
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url))

    def loaded_once(*, readings: bool, charts: bool) -> None:
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=10000)
        page.wait_for_timeout(3000)
        assert sum(urlsplit(u).path == "/api/v1/devices" for u in urls) == 2, urls
        paths = Counter(urlsplit(u).path for u in urls if "/readings" in u or "/panels/" in u)
        assert any("/readings" in p for p in paths) == readings, paths
        assert any(p.endswith("/chart") for p in paths) == charts, paths
        assert all(n == 1 for n in paths.values()), paths

    page.goto(f"{BASE}/devices/{plug}")
    expect(page.locator(".uplot").first).to_be_visible(timeout=10000)
    loaded_once(readings=True, charts=False)

    urls.clear()
    page.goto(f"{BASE}/locations/greenhouse")
    figure = page.get_by_role("figure", name="Greenhouse temperatures")
    expect(figure.locator("figcaption")).to_contain_text("Outdoors", timeout=10000)
    loaded_once(readings=False, charts=True)

    # The home page draws the greenhouse's panel too (docs/specs/home-panels.md).
    urls.clear()
    page.goto(f"{BASE}/")
    expect(figure.locator("figcaption")).to_contain_text("Outdoors", timeout=10000)
    loaded_once(readings=False, charts=True)


def check_rename_form(page: Page, base: str) -> None:
    """ADR-0016 criterion 11: focus moves into the form and back, errors are announced.

    Leaves the device's name unchanged: the only submit is a name Sensable refuses with 422.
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


def test_charts_redraw_when_the_color_scheme_changes(browser: Browser) -> None:
    # Issue #97: a chart reads its colors when it draws, so the system switching between light
    # and dark redraws each chart on the open page, from the data it already holds.
    page = login(browser, "you@example.com", color_scheme="light")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url))

    def redrawn(path: str) -> None:
        page.emulate_media(color_scheme="light")
        page.goto(BASE + path)
        expect(page.locator(".uplot").first).to_be_visible(timeout=10000)
        page.wait_for_timeout(1000)
        page.evaluate("document.querySelectorAll('.uplot').forEach(e => e.dataset.drawn = 'light')")
        urls.clear()
        page.emulate_media(color_scheme="dark")
        expect(page.locator(".uplot[data-drawn]")).to_have_count(0, timeout=5000)
        expect(page.locator(".uplot").first).to_be_visible()
        assert not [u for u in urls if "/readings" in u or "/chart" in u], urls

    redrawn(f"/devices/{plug}")
    redrawn("/locations/greenhouse")


def test_chart_readout_under_the_reticle(browser: Browser) -> None:
    """docs/specs/chart-panel-readout.md, criterion 9: the readout under a chart panel's reticle,
    by touch and by mouse, on the greenhouse page's chart panel."""

    def open_chart(page: Page) -> tuple[Locator, Locator, Locator]:
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
        figure = page.get_by_role("figure", name="Greenhouse temperatures")
        # Both lines need a reading, which a freshly started stack may not have yet; the chart's
        # text alternative says "latest ..." for each line that has one.
        deadline = time.monotonic() + 30
        while True:
            page.goto(BASE + "/locations/greenhouse")
            expect(figure.locator(".u-over")).to_be_visible(timeout=10000)
            if figure.locator(".sr-only li", has_text="latest").count() == 2:
                break
            assert time.monotonic() < deadline, "the greenhouse chart never had data"
            page.wait_for_timeout(1000)
        return figure, figure.locator(".u-over"), figure.locator("table.readout")

    def show_readout(
        page: Page, over: Locator, readout: Locator, at: Callable[[FloatRect], None]
    ) -> FloatRect:
        """Points at the plot until the readout shows; returns the plot's box. Until the reticle
        is shown the chart redraws on each reload, which can leave no plot to measure or put a
        new one under the pointer; once it is shown, redraws wait for it to hide."""
        deadline = time.monotonic() + 30
        while True:
            box = over.bounding_box()
            if box:
                at(box)
                try:
                    expect(readout).to_be_visible(timeout=2000)
                    return box
                except AssertionError:
                    pass
            assert time.monotonic() < deadline, "the readout never showed"
            page.wait_for_timeout(500)

    # A cleared simulated device reports on the simulator's next tick, with its ordinary readings.
    sim("clear", "greenhouse_th")
    sim("clear", "outdoor_th")

    def reticle_shown(page: Page) -> bool:
        return page.evaluate(
            """() => {
              const x = document.querySelector('.u-cursor-x').getBoundingClientRect();
              const o = document.querySelector('.u-over').getBoundingClientRect();
              return x.left >= o.left && x.left <= o.right;
            }"""
        )

    # Touch.
    page = login(
        browser,
        "you@example.com",
        viewport={"width": 390, "height": 844},
        is_mobile=True,
        has_touch=True,
    )
    figure, over, readout = open_chart(page)

    # The taps on the plot are on its last whole pixel (a tap lands on a whole pixel), which is
    # within a pixel of its right edge, where uPlot moves the reticle onto the edge. There each
    # line's cursor point is its latest reading. So is the line's value that decides which line
    # a tap is on, while that reading is within FOCUS_PX of the edge, as one just taken after
    # `sim clear` is. A tap at the edge, level with a line's point, is then on that line however
    # steep the line is.
    def last_pixel(b: FloatRect) -> int:
        return math.ceil(b["x"] + b["width"]) - 1

    box = show_readout(
        page,
        over,
        readout,
        lambda b: page.touchscreen.tap(last_pixel(b), b["y"] + b["height"] / 2),
    )
    edge = last_pixel(box)
    assert page.evaluate(
        """() => {
          const x = document.querySelector('figure.chart .u-cursor-x').getBoundingClientRect();
          const o = document.querySelector('figure.chart .u-over').getBoundingClientRect();
          return Math.abs(x.left - o.right) < 0.5;
        }"""
    ), "the reticle is not on the plot's right edge"
    rows = readout.locator("tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.nth(0).locator("th")).to_contain_text("Greenhouse sensor")
    expect(rows.nth(1).locator("th")).to_contain_text("Outdoors")
    for i in range(2):
        cells = rows.nth(i).locator("td")
        expect(cells.nth(0)).to_have_text(re.compile(r"\d{4}, \d{1,2}:\d\d"))
        expect(cells.nth(1)).to_have_text(re.compile(r"^-?[\d.,]+ °[CF]$"))
    assert reticle_shown(page)

    # A tap on a line's reading puts it under the reticle: its row, and only it, is bold. The
    # reading is where uPlot put that line's cursor point, which it draws whether the line has
    # one reading or many; a line with one reading may draw nothing on the canvas. The second
    # line goes first, so the tap on the first line has to move the bold row to it.
    def point_y(n: int) -> float:
        y = page.evaluate(
            """(n) => {
              const r = document.querySelectorAll('figure.chart .u-cursor-pt')[n]
                .getBoundingClientRect();
              return r.width ? r.top + r.height / 2 : null;
            }""",
            n,
        )
        assert y is not None, f"line {n + 1} has no cursor point"
        return y

    for line in (2, 1):
        page.touchscreen.tap(edge, point_y(line - 1))
        expect(readout.locator("tbody tr.focused")).to_have_count(1)
        expect(rows.nth(line - 1)).to_have_class(re.compile(r"\bfocused\b"))
    # A tap on a button below the card lands on it, and hides the readout and the reticle.
    page.evaluate(
        """() => {
          const b = document.createElement('button');
          b.id = 'below';
          b.textContent = 'Below';
          b.onclick = () => { b.dataset.tapped = 'yes'; };
          document.querySelector('figure.chart').closest('section').after(b);
        }"""
    )
    below = page.locator("#below")
    below.scroll_into_view_if_needed()
    expect(readout).to_be_visible()
    target = below.bounding_box()
    assert target
    page.touchscreen.tap(target["x"] + target["width"] / 2, target["y"] + target["height"] / 2)
    expect(readout).to_have_count(0)
    expect(below).to_have_attribute("data-tapped", "yes")
    assert not reticle_shown(page)
    page.context.close()

    # Mouse.
    page = login(browser, "you@example.com")
    figure, over, readout = open_chart(page)
    box = show_readout(
        page,
        over,
        readout,
        lambda b: page.mouse.move(b["x"] + b["width"] * 0.9, b["y"] + b["height"] / 2),
    )
    x = box["x"] + box["width"] * 0.9
    # Down onto the readout, across the x-axis labels, it stays.
    table = readout.bounding_box()
    assert table
    page.mouse.move(x, table["y"] + table["height"] / 2, steps=10)
    expect(readout).to_be_visible()
    assert reticle_shown(page)
    # Out of the card, it goes.
    card = figure.bounding_box()
    assert card
    page.mouse.move(x, card["y"] - 10, steps=10)
    expect(readout).to_have_count(0)
    assert not reticle_shown(page)
    page.context.close()


def test_admin_rename_form_focus_and_errors(browser: Browser) -> None:
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    check_rename_form(page, BASE)


def test_device_command_shows_applied(browser: Browser) -> None:
    # docs/specs/command-tracking.md, criterion 17: the simulated plug takes the command and
    # reports the new state, which ends the intent as applied.
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    page.goto(f"{BASE}/devices/{plug}")
    control = page.get_by_role("region", name="Control")
    page.once("dialog", lambda d: d.accept())
    control.get_by_role("button", name=re.compile(r"^State: ")).click()
    # The State control's own line; the section's line for a refused command follows it.
    expect(control.get_by_role("status").first).to_have_text("Applied.", timeout=20000)


def test_device_setting_shows_applied(browser: Browser) -> None:
    # docs/specs/remote-settings.md, criterion 6: the simulated sensor applies the setting and
    # reports it, which ends the request as applied. Puts celsius back before it ends.
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    th = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_th")
    page.goto(f"{BASE}/devices/{th}")
    section = page.get_by_role("region", name="Settings on the device")
    units = section.get_by_role("combobox", name="Temperature units")
    form = section.locator("form").filter(
        has=page.get_by_role("combobox", name="Temperature units")
    )
    for value in ("fahrenheit", "celsius"):
        units.select_option(value)
        form.get_by_role("button", name="Save").click()
        # This round's own request, not the last round's, which also reads "Applied".
        wait_until(
            page,
            """async ([id, v]) => {
                const r = await fetch(`/api/v1/devices/${id}/remote-settings`);
                const s = (await r.json()).find((x) => x.key === 'temperature_units');
                return s.request?.value === v && s.request.status === 'applied';
            }""",
            [th, value],
        )
        expect(form.get_by_role("status")).to_contain_text("Applied", timeout=5000)
        expect(form.get_by_role("button", name="Save")).to_be_focused()


def test_a_rule_switches_the_plug_and_a_hand_switch_pauses_it(browser: Browser) -> None:
    """docs/specs/automations.md, criterion 15: an admin adds a rule on the plug from the
    greenhouse thermometer; a simulated reading past its value switches the plug; the plug's
    own button pauses the rule; Resume ends the pause. Leaves the plug with no rules and the
    thermometer reporting its simulated values."""
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    th = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_th")
    page.goto(f"{BASE}/devices/{plug}")
    control = page.get_by_role("region", name="Control").get_by_role(
        "button", name=re.compile(r"^State: ")
    )
    expect(control).to_be_visible(timeout=20000)
    was_on = "State: On" in (control.text_content() or "")
    wanted = "Off" if was_on else "On"
    rules = page.get_by_role("region", name="Automation rules")
    rules.get_by_role("button", name="Add rules").click()
    rules.get_by_role("button", name="Add a rule").click()
    rules.get_by_label("Turn", exact=True).select_option(wanted.lower())
    rules.get_by_label("When", exact=True).select_option(value=th)
    # The simulated thermometer lists Battery first; a rule starts on its main reading (#197).
    expect(rules.get_by_label("Reading", exact=True)).to_have_value("temperature")
    rules.get_by_label("Is", exact=True).select_option("above")
    value = rules.get_by_role("spinbutton", name=re.compile(r"^Value"))
    fahrenheit = rules.get_by_label("Value (°F)", exact=True).count() > 0
    value.fill("113" if fahrenheit else "45")
    size = page.viewport_size
    assert size is not None
    rules.screenshot(path=SHOTS / "rules-form.png")
    page.set_viewport_size({"width": 390, "height": 844})
    rules.screenshot(path=SHOTS / "rules-form-mobile.png")
    page.set_viewport_size(size)
    rules.get_by_role("button", name="Save").click()
    status = rules.get_by_role("status")
    try:
        sim("set", "greenhouse_th", "temperature", "50")
        expect(control).to_contain_text(f"State: {wanted}", timeout=30000)
        expect(status).to_contain_text(f"{wanted}:", timeout=20000)
        page.screenshot(path=SHOTS / "rules.png", full_page=True)

        sim("switch", "greenhouse_plug")
        expect(status).to_contain_text("Paused until", timeout=30000)
        expect(control).to_contain_text(f"State: {'On' if was_on else 'Off'}")

        rules.get_by_role("button", name="Resume").click()
        expect(control).to_contain_text(f"State: {wanted}", timeout=30000)
        expect(status).not_to_contain_text("Paused")
    finally:
        sim("clear", "greenhouse_th")
        page.once("dialog", lambda d: d.accept())
        rules.get_by_role("button", name="Remove all").click()
        expect(rules.get_by_text("No rules.")).to_be_visible()


def test_pwa_assets_and_service_worker(browser: Browser) -> None:
    page = login(browser, "you@example.com")
    expect(page.get_by_role("figure", name="Greenhouse temperatures")).to_be_visible(timeout=20000)
    manifest = page.evaluate(
        "fetch('/manifest.webmanifest',{credentials:'omit'}).then(r=>r.json())"
    )
    assert manifest["display"] == "standalone" and len(manifest["icons"]) >= 3
    scope = page.evaluate("navigator.serviceWorker.ready.then(r => r.scope)")
    assert scope == f"{BASE}/"


def test_license_notices_ship_with_the_app(browser: Browser) -> None:
    # The image carries LICENSE and NOTICE, and the app serves the licenses of the packages its
    # web bundle and service worker include (#260). An unknown path answers with index.html, so
    # the text, not the status, shows the file is there.
    def image_file(name: str) -> str:
        return subprocess.run(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "app-blue",
                "cat",
                f"/usr/share/doc/sensable/{name}",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    assert "Apache License" in image_file("LICENSE")
    notice = image_file("NOTICE")
    assert "zigbee-herdsman-converters" in notice and "Permission is hereby granted" in notice
    page = login(browser, "you@example.com")
    for path, package in (
        ("/third-party-licenses.md", "## svelte"),
        ("/third-party-licenses-sw.md", "## workbox-precaching"),
    ):
        text = page.evaluate(f"fetch('{path}').then(r => r.text())")
        assert package in text and "Permission is hereby granted" in text, path
        # Vite writes a package's heading with nothing under it when the package has no license
        # file, so every entry must carry text.
        entries = text.split("\n## ")[1:]
        assert entries and all(e.partition("\n")[2].strip() for e in entries), path


def test_sign_in_after_expiry_from_home(browser: Browser) -> None:
    # On /, the service worker's precache holds the page itself, so Sign in's reload must
    # still reach the proxy rather than the cached copy.
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.evaluate(
        "navigator.serviceWorker.controller || new Promise(r =>"
        " navigator.serviceWorker.addEventListener('controllerchange', r))"
    )
    page.context.clear_cookies()
    nav = page.get_by_role("navigation")
    nav.get_by_role("link", name="Alerts").click()
    banner = page.get_by_role("alert").filter(has_text="Your session has expired.")
    expect(banner).to_be_visible()
    nav.get_by_role("link", name="Home").click()
    expect(page).to_have_url(f"{BASE}/")
    banner.get_by_role("button", name="Sign in").click()
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    expect(banner).to_have_count(0)
    expect(page).to_have_url(f"{BASE}/")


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
    """docs/specs/chart-panel.md criteria 12 to 15, from location-panels.md's 19, with the
    editor on the Administration page and Device settings on the Devices page (admin-page.md
    criteria 1, 12; devices-page.md criterion 7).

    The switch is one-way, so this runs after every test that reads device settings from the
    config, and before test_manage_locations_last. Leaves greenhouse_plug visible, designated
    "Space heater", the greenhouse with only its Greenhouse temperatures panel, and no home
    panel.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Devices").click()
    expect(page).to_have_url(f"{BASE}/devices")
    expect(page.get_by_role("heading", level=1)).to_have_text("Devices")
    section = page.get_by_role("region", name="Device settings")
    section.get_by_role("button", name="Manage device settings in Sensable").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("one-way")
    expect(dialog).to_contain_text("1 panel,")
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    dialog.get_by_role("button", name="Switch").click()
    expect(section.get_by_role("status")).to_contain_text("managed in Sensable")
    expect(section.get_by_text("No hidden devices.")).to_be_visible()

    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    card = page.locator(f'a[href="/devices/{quote(plug["id"], safe="")}"]')

    # The plug's designation, copied by the switch, renamed on its device page; a refused name
    # is announced.
    page.goto(f"{BASE}/devices/{plug['id']}")
    expect(page.get_by_role("region", name="Device", exact=True)).to_contain_text("Appliance")
    name = page.get_by_label("Appliance name")
    expect(name).to_have_value("Heater")
    name.fill("   ")
    page.get_by_role("button", name="Save designation").click()
    expect(page.get_by_role("alert")).to_contain_text("name")
    name.fill("Space heater")
    page.get_by_role("button", name="Save designation").click()
    expect(page.get_by_role("status").filter(has_text="Designation saved.")).to_be_visible()
    expect(page.get_by_role("region", name="Device", exact=True)).to_contain_text(
        "Space heater, running while power is above 50 W"
    )

    # The home page's greenhouse group: its panel in place of its devices, the heading linking
    # to its page (docs/specs/home-panels.md).
    page.goto(f"{BASE}/")
    greenhouse = page.get_by_role("region", name="Greenhouse", exact=True)
    expect(greenhouse.get_by_role("figure", name="Greenhouse temperatures")).to_be_visible(
        timeout=10000
    )
    expect(card).to_have_count(0)
    greenhouse.get_by_role("link", name="Greenhouse", exact=True).click()
    expect(page).to_have_url(f"{BASE}/locations/greenhouse")
    expect(page.get_by_role("heading", level=1)).to_have_text("Greenhouse")
    temps = page.get_by_role("figure", name="Greenhouse temperatures").locator("figcaption")
    expect(temps).to_contain_text(re.compile(r"Greenhouse sensor \(°[CF]\)"), timeout=10000)
    expect(temps).to_contain_text(re.compile(r"Outdoors \(°[CF]\)"))
    expect(temps).to_contain_text("Shaded: Space heater running")
    # The skip link is a fragment of this page, which the browser follows by focusing main.
    page.get_by_role("link", name="Skip to content").focus()
    page.keyboard.press("Enter")
    expect(page.locator("main#content")).to_be_focused()
    expect(page).to_have_url(f"{BASE}/locations/greenhouse#content")
    expect(page.get_by_role("button", name="Add panel")).to_have_count(0)

    page.get_by_role("link", name="Edit panels").click()
    expect(page).to_have_url(f"{BASE}/admin?location=greenhouse")
    editor = page.get_by_role("region", name="Edit panels")
    expect(editor.get_by_role("heading", name="Edit panels")).to_be_focused()
    expect(editor.get_by_label("Show panels of")).to_have_value("greenhouse")
    page.get_by_role("button", name="Add panel").click()
    title = page.get_by_label("Title")
    expect(title).to_be_focused()
    title.fill("   ")
    page.get_by_role("button", name="Save panel").click()
    expect(page.get_by_role("alert")).to_contain_text("title")
    expect(title).to_be_focused()
    title.fill("Greenhouse humidity")
    page.get_by_label("Line 1 device").select_option(label="Greenhouse sensor")
    page.get_by_label("Line 1 property").select_option("humidity")
    add_line = page.get_by_role("button", name="Add line")
    add_line.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_label("Line 2 device")).to_be_focused()
    page.get_by_role("button", name="Remove line 2").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_label("Line 1 device")).to_be_focused()
    page.get_by_label("Space heater (Greenhouse outlet)").check()
    page.get_by_role("button", name="Save panel").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("button", name="Edit Greenhouse humidity")).to_be_focused()
    page.get_by_role("link", name="View Greenhouse").click()
    expect(page).to_have_url(f"{BASE}/locations/greenhouse")
    expect(page.get_by_role("heading", name="Greenhouse humidity", exact=True)).to_be_visible()
    humid = page.get_by_role("figure", name="Greenhouse humidity").locator("figcaption")
    expect(humid).to_contain_text("Greenhouse sensor (%)", timeout=10000)
    expect(humid).to_contain_text("Shaded: Space heater running")

    page.goto(f"{BASE}/admin?location=greenhouse")

    up = page.get_by_role("button", name="Move Greenhouse humidity up")
    expect(up).to_be_enabled()
    up.focus()
    page.keyboard.press("Enter")
    expect(
        page.get_by_role("status").filter(has_text="Moved Greenhouse humidity up")
    ).to_be_visible()
    # At the top its up button is disabled, so focus stays on the panel's down button.
    expect(page.get_by_role("button", name="Move Greenhouse humidity down")).to_be_focused()
    expect(editor.get_by_role("listitem").nth(0)).to_contain_text("Greenhouse humidity")

    page.goto(f"{BASE}/locations/no-such-place")
    expect(page.get_by_role("heading", level=1)).to_have_text("Location not found")

    page.goto(f"{BASE}/devices/{plug['id']}")
    expect(page.get_by_role("heading", name="History")).to_be_visible()
    expect(page.get_by_role("button", name="Add panel")).to_have_count(0)

    page.get_by_role("button", name="Hide device").click()
    page.get_by_role("dialog").get_by_role("button", name="Hide").click()
    expect(page).to_have_url(f"{BASE}/")
    hidden = f"{plug['label']} is hidden"
    expect(page.get_by_role("status").filter(has_text=hidden)).to_be_visible()
    page.goto(f"{BASE}/locations/greenhouse")
    expect(card).to_have_count(0)
    expect(temps).to_contain_text("Outdoors", timeout=10000)
    expect(humid).to_contain_text("Greenhouse sensor (%)")
    expect(page.get_by_text("Space heater running")).to_have_count(0)

    page.goto(f"{BASE}/devices")
    section.get_by_role("button", name=f"Unhide {plug['label']}").click()
    expect(section.get_by_role("status")).to_contain_text("shown again")
    page.goto(f"{BASE}/locations/greenhouse")
    expect(card).to_have_count(1)
    expect(temps).to_contain_text("Shaded: Space heater running", timeout=10000)

    page.goto(f"{BASE}/admin?location=greenhouse")
    page.get_by_role("button", name="Remove Greenhouse humidity").click()
    page.get_by_role("dialog").get_by_role("button", name="Remove").click()
    expect(page.get_by_role("heading", name="Edit panels")).to_be_focused()
    expect(editor.get_by_role("status")).to_have_text("Removed Greenhouse humidity.")
    expect(editor.get_by_role("listitem").filter(has_text="Greenhouse humidity")).to_have_count(0)

    # A panel with no location, at the top of the home page (docs/specs/home-panels.md).
    page.goto(f"{BASE}/admin")
    expect(editor.get_by_label("Show panels of")).to_have_value("")
    page.get_by_role("button", name="Add panel").click()
    expect(page.get_by_label("Location", exact=True)).to_have_value("")
    page.get_by_label("Title").fill("Inside and out")
    page.get_by_label("Line 1 device").select_option(label="Greenhouse sensor")
    page.get_by_label("Line 1 property").select_option("temperature")
    page.get_by_role("button", name="Add line").click()
    page.get_by_label("Line 2 device").select_option(label="Outdoor ambient")
    page.get_by_label("Line 2 property").select_option("temperature")
    page.get_by_label("Line 2 color").select_option(label="Pink")
    page.get_by_role("button", name="Save panel").click()
    expect(page.get_by_role("button", name="Edit Inside and out")).to_be_focused()
    page.get_by_role("link", name="View Home page").click()
    expect(page).to_have_url(f"{BASE}/")
    compare = page.get_by_role("figure", name="Inside and out")
    expect(compare.locator("figcaption")).to_contain_text("Outdoor ambient", timeout=10000)
    keys = compare.locator(".legend svg.key line")
    expect(keys.nth(0)).to_have_attribute("stroke", "var(--chart-1)")
    expect(keys.nth(1)).to_have_attribute("stroke", "var(--chart-6)")  # chosen: Pink
    headings = page.locator("main h2")
    expect(headings.first).to_have_text("Inside and out")
    expect(headings.nth(1)).to_have_text("Greenhouse")
    for region in ("Greenhouse", "Porch (ambient)"):
        expect(
            page.get_by_role("region", name=region, exact=True).get_by_role(
                "figure", name="Inside and out"
            )
        ).to_have_count(0)

    page.goto(f"{BASE}/admin")
    page.get_by_role("button", name="Remove Inside and out").click()
    page.get_by_role("dialog").get_by_role("button", name="Remove").click()
    expect(editor.get_by_role("status")).to_have_text("Removed Inside and out.")
    page.goto(f"{BASE}/")
    expect(page.get_by_role("figure", name="Inside and out")).to_have_count(0)


def test_choose_what_a_card_shows(browser: Browser) -> None:
    """An admin chooses the outdoor sensor's card readings (docs/specs/card-properties.md).

    Runs after test_manage_device_settings, which makes the switch, and leaves the card on
    Automatic.
    """
    page = login(browser, "you@example.com")
    card = page.locator("a.device", has_text="Outdoor ambient")
    expect(card.locator("dt")).to_have_text(["Temperature", "Humidity"], timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    outdoor = next(d for d in devices["items"] if d["friendly_name"] == "outdoor_th")

    page.goto(f"{BASE}/devices/{outdoor['id']}")
    group = page.get_by_role("group", name="Card")
    group.get_by_label("Choose").check()
    expect(group.get_by_label("Reading 1")).to_have_value("temperature")
    group.get_by_label("Reading 1").select_option("humidity")
    group.get_by_label("Reading 2").select_option("temperature")
    group.get_by_role("button", name="Save card").click()
    expect(page.get_by_role("status").filter(has_text="Card saved.")).to_be_visible()

    page.goto(f"{BASE}/")
    expect(card.locator("dt")).to_have_text(["Humidity", "Temperature"], timeout=20000)
    card.screenshot(path=SHOTS / "card-chosen-readings.png")

    page.goto(f"{BASE}/devices/{outdoor['id']}")
    group.get_by_label("Automatic").check()
    group.get_by_role("button", name="Save card").click()
    expect(page.get_by_role("status").filter(has_text="Card saved.")).to_be_visible()
    page.goto(f"{BASE}/")
    expect(card.locator("dt")).to_have_text(["Temperature", "Humidity"], timeout=20000)


def test_label_a_device(browser: Browser) -> None:
    """An admin relabels the outdoor sensor (docs/specs/device-labels.md).

    Runs after test_manage_device_settings, whose switch copies the file's labels, and sets the
    original label back for the tests after it.
    """
    page = login(browser, "you@example.com")
    heading = page.get_by_role("heading", level=3)
    expect(heading.filter(has_text="Outdoor ambient")).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    outdoor = next(d for d in devices["items"] if d["friendly_name"] == "outdoor_th")
    assert outdoor["stored_label"] == "Outdoor ambient"

    def relabel(text: str, shown: str) -> None:
        page.goto(f"{BASE}/devices/{outdoor['id']}")
        page.get_by_label("Label", exact=True).fill(text)
        page.get_by_role("button", name="Save label").click()
        expect(page.get_by_role("status").filter(has_text="Label saved.")).to_be_visible()
        page.goto(f"{BASE}/")
        expect(heading.filter(has_text=shown)).to_be_visible(timeout=20000)

    relabel("Porch sensor", "Porch sensor")
    relabel("", "outdoor_th")
    relabel("Outdoor ambient", "Outdoor ambient")


def test_device_kinds(browser: Browser) -> None:
    """An admin adds the kind Light and gives it to the greenhouse sensor
    (docs/specs/designation-kinds.md, criterion 7).

    Runs after test_manage_device_settings, whose switch puts device settings in Sensable, and
    leaves no kind and greenhouse_th without a designation.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    th = next(d for d in devices["items"] if d["friendly_name"] == "greenhouse_th")

    page.goto(f"{BASE}/admin")
    kinds = page.get_by_role("region", name="Device kinds")
    expect(kinds).to_contain_text("Built in: Powered appliance.")
    kinds.get_by_label("New kind").fill("Light")
    kinds.get_by_role("button", name="Add a kind").click()
    expect(kinds.get_by_role("status")).to_have_text("Kind added.")

    page.goto(f"{BASE}/devices/{th['id']}")
    page.get_by_label("Designation kind").select_option(label="Light")
    page.get_by_label("Name", exact=True).fill("Grow light")
    page.get_by_label("Property", exact=True).select_option("temperature")
    page.get_by_role("button", name="Save designation").click()
    expect(page.get_by_role("status").filter(has_text="Designation saved.")).to_be_visible()
    info = page.get_by_role("region", name="Device", exact=True)
    expect(info.get_by_role("term").filter(has_text="Light")).to_have_text("Light")
    expect(info).to_contain_text("Grow light, running while temperature is above 0 °C")

    page.goto(f"{BASE}/admin")
    expect(kinds).to_contain_text("Used by 1 device")
    expect(kinds.get_by_role("button", name="Remove Light")).to_be_disabled()

    page.goto(f"{BASE}/devices/{th['id']}")
    page.get_by_role("button", name="Remove designation").click()
    expect(page.get_by_role("status").filter(has_text="Designation removed.")).to_be_visible()

    page.goto(f"{BASE}/admin")
    kinds.get_by_role("button", name="Remove Light").click()
    expect(kinds.get_by_role("status")).to_have_text("Kind removed.")
    expect(kinds).to_contain_text("No kinds yet.")


def test_override_a_property(browser: Browser) -> None:
    """An admin overrides a property's label and clears it (docs/specs/transports.md,
    criteria 14 and 37). Leaves no override behind."""
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)

    def outdoor() -> dict:
        devices = page.evaluate(
            "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
        )
        return next(d for d in devices["items"] if d["friendly_name"] == "outdoor_th")

    def humidity() -> dict:
        return next(p for p in outdoor()["properties"] if p["property"] == "humidity")

    before = humidity()
    assert before["override"] is None
    shown = before["label"] or before["name"]
    page.goto(f"{BASE}/devices/{outdoor()['id']}")
    section = page.get_by_role("region", name="Properties")

    def row(name: str):
        header = page.get_by_role("rowheader", name=name, exact=True)
        return section.get_by_role("row").filter(has=header)

    expect(row(shown)).to_contain_text(before["unit"])
    # The Actions header is read by screen readers only, so it takes up no width.
    actions = section.get_by_role("columnheader", name="Actions", exact=True).locator("span")
    box = actions.bounding_box()
    assert box is not None and box["width"] <= 1 and box["height"] <= 1, box

    section.get_by_role("button", name=f"Edit {shown}", exact=True).click()
    form = section.get_by_role("form", name=f"Override {shown}", exact=True)
    expect(form.get_by_role("heading", name=f"Override {shown}", exact=True)).to_be_focused()
    label = form.get_by_role("group", name="Label")
    label.get_by_role("checkbox", name="Override").check()
    label.get_by_role("textbox", name="Label").fill("Relative humidity")
    form.get_by_role("button", name="Save", exact=True).click()
    expect(section.get_by_role("status")).to_have_text(f"Saved the override of {shown}.")
    expect(row("Relative humidity")).to_contain_text("Override, over")
    assert humidity()["override"] == {"label": "Relative humidity"}
    assert humidity()["label"] == "Relative humidity"

    section.get_by_role("button", name="Edit Relative humidity", exact=True).click()
    form = section.get_by_role("form", name="Override Relative humidity", exact=True)
    form.get_by_role("button", name="Clear override", exact=True).click()
    expect(section.get_by_role("status")).to_have_text("Cleared the override of Relative humidity.")
    expect(row(shown)).not_to_contain_text("Override")
    assert humidity()["override"] is None
    assert humidity()["label"] == before["label"]


def test_override_typed_values(browser: Browser) -> None:
    """An admin adds an enum value that reads as a number, as text, and sees the inherited
    values of the field the override names (docs/specs/transports.md, criteria 39 and 40).
    Leaves no override behind."""
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)

    def outdoor() -> dict:
        devices = page.evaluate(
            "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
        )
        return next(d for d in devices["items"] if d["friendly_name"] == "outdoor_th")

    def units() -> dict:
        return next(p for p in outdoor()["properties"] if p["property"] == "temperature_units")

    before = units()
    assert before["override"] is None
    shown = before["label"] or before["name"]
    page.goto(f"{BASE}/devices/{outdoor()['id']}")
    section = page.get_by_role("region", name="Properties")

    section.get_by_role("button", name=f"Edit {shown}", exact=True).click()
    form = section.get_by_role("form", name=f"Override {shown}", exact=True)
    values = form.get_by_role("group", name="Values")
    values.get_by_role("checkbox", name="Override").check()
    values.get_by_role("button", name="Add value", exact=True).click()
    added = values.get_by_role("textbox", name=f"Value {len(before['values']) + 1}", exact=True)
    expect(added).to_be_focused()
    added.fill("1")
    form.get_by_role("button", name="Save", exact=True).click()
    expect(section.get_by_role("status")).to_have_text(f"Saved the override of {shown}.")
    after = units()
    assert after["override"] == {"values": [*before["values"], "1"]}
    assert after["below"] == {"values": before["values"]}

    section.get_by_role("button", name=f"Edit {shown}", exact=True).click()
    form = section.get_by_role("form", name=f"Override {shown}", exact=True)
    values = form.get_by_role("group", name="Values")
    values.get_by_role("checkbox", name="Override").uncheck()
    expect(values).to_contain_text(f"From Device: {', '.join(before['values'])}")
    form.get_by_role("button", name="Clear override", exact=True).click()
    expect(section.get_by_role("status")).to_have_text(f"Cleared the override of {shown}.")
    assert units()["override"] is None


def test_site_defaults_reach_a_user_and_the_manifest(browser: Browser) -> None:
    """site-settings.md criterion 9: an admin changes the default theme and the description; an
    open page of a user with no saved preferences takes the theme, and the manifest answers the
    description. Puts both back."""
    viewer = login(browser, "family@example.com", color_scheme="light")
    expect(viewer.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    scheme = "document.documentElement.style.colorScheme"
    assert viewer.evaluate(scheme) == ""

    admin = login(browser, "you@example.com")
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    admin.goto(f"{BASE}/admin")
    section = admin.get_by_role("region", name="Site")
    defaults = section.get_by_role("group", name="Defaults for each user's preferences")
    app_group = section.get_by_role("group", name="Installed app")

    def save(theme: str, description: str) -> None:
        defaults.get_by_label("Theme").select_option(theme)
        defaults.get_by_role("button", name="Save defaults").click()
        expect(site_status(section)).to_have_text("Defaults saved.")
        app_group.get_by_label("Description").fill(description)
        app_group.get_by_role("button", name="Save app details").click()
        expect(site_status(section)).to_have_text("App details saved.")

    save("dark", "E2E watch")
    html = viewer.locator("html")
    expect(html).to_have_attribute("style", re.compile("color-scheme: dark"), timeout=10000)
    expect(viewer.locator('meta[name="description"]')).to_have_attribute("content", "E2E watch")
    manifest = viewer.evaluate(
        "fetch('/manifest.webmanifest',{credentials:'omit'}).then(r=>r.json())"
    )
    assert manifest["description"] == "E2E watch"
    assert manifest["name"] == admin.evaluate("fetch('/api/v1/site').then(r=>r.json())")["name"]
    section.screenshot(path=SHOTS / "site-settings.png")

    save("system", "Sensor monitoring and alerts")
    expect(html).not_to_have_attribute("style", re.compile("color-scheme"), timeout=10000)


def _solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """A real PNG of one color."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(rgb) * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


# Decodes a served icon in the page, without a session, and reads the given pixels as RGBA.
PIXELS = """async ([url, points]) => {
  const r = await fetch(url, {credentials: 'omit'});
  const image = await createImageBitmap(await r.blob());
  const canvas = new OffscreenCanvas(image.width, image.height);
  const ctx = canvas.getContext('2d');
  ctx.drawImage(image, 0, 0);
  return {
    status: r.status,
    type: r.headers.get('content-type'),
    size: [image.width, image.height],
    px: points.map(([x, y]) => Array.from(ctx.getImageData(x, y, 1, 1).data)),
  };
}"""


def _near(got: list[int], want: tuple[int, int, int, int]) -> bool:
    return all(abs(g - w) <= 3 for g, w in zip(got, want, strict=True))


def test_an_admin_sets_the_app_icon_from_one_image(browser: Browser) -> None:
    """app-icons.md criteria 7 and 8: an admin picks a 2:1 image of one color; the four icons are
    drawn in the page, saved, named by the manifest and served without a session, each a square
    of its size with the image placed as Behavior 2 says. Puts the built-in icon back."""
    red, theme = (200, 30, 30, 255), (15, 20, 22, 255)  # theme: the built-in #0f1416
    admin = login(browser, "you@example.com")
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    assert (
        admin.evaluate("fetch('/api/v1/site').then(r=>r.json())")["branding"]["theme_color"]
        == "#0f1416"
    )
    admin.goto(f"{BASE}/admin")
    group = admin.get_by_role("region", name="Site").get_by_role("group", name="App icon")
    group.get_by_label("Image").set_input_files(
        {"name": "wide.png", "mimeType": "image/png", "buffer": _solid_png(200, 100, red[:3])}
    )
    previews = group.get_by_role("img", name=re.compile("^New "))
    expect(previews).to_have_count(4)
    # The previews are data: URLs, which the page's CSP allows: each one decoded.
    for i in range(4):
        expect(previews.nth(i)).to_have_js_property("complete", True)
        assert previews.nth(i).evaluate("img => img.naturalWidth") > 0
    group.get_by_role("button", name="Save app icon").click()
    expect(group.get_by_role("status")).to_have_text("App icon saved.")
    group.screenshot(path=SHOTS / "app-icon.png")

    manifest = admin.evaluate(
        "fetch('/manifest.webmanifest',{credentials:'omit'}).then(r=>r.json())"
    )
    srcs = [i["src"] for i in manifest["icons"]]
    assert all(src.startswith("/icons/site/") for src in srcs), srcs
    urls = admin.evaluate("fetch('/api/v1/site/settings').then(r=>r.json())")["icons"]["urls"]
    assert srcs == [urls["icon_192"], urls["icon_512"], urls["maskable_512"]]

    def icon(name: str, points: list[tuple[int, int]]) -> dict[str, object]:
        got: dict[str, object] = admin.evaluate(PIXELS, [urls[name], points])
        assert got["status"] == 200 and got["type"] == "image/png", (name, got)
        return got

    assert icon("icon_192", [])["size"] == [192, 192]
    # 512 square, the image 512 x 256 from y 128: the center is the image, above it transparent.
    got = icon("icon_512", [(256, 256), (256, 64)])
    assert got["size"] == [512, 512]
    center, band = got["px"]  # type: ignore[misc]
    assert _near(center, red) and band[3] == 0, got
    # The 57% box spans x 111 to 401; on the center line, just inside it is the image, just
    # outside it the theme color.
    got = icon("maskable_512", [(256, 256), (116, 256), (105, 256)])
    assert got["size"] == [512, 512]
    center, inside, outside = got["px"]  # type: ignore[misc]
    assert _near(center, red) and _near(inside, red) and _near(outside, theme), got
    # 180 square, the image 180 x 90 from y 45: the band above it is the theme color.
    got = icon("apple_180", [(90, 90), (90, 20)])
    assert got["size"] == [180, 180]
    center, band = got["px"]  # type: ignore[misc]
    assert _near(center, red) and _near(band, theme), got
    expect(admin.locator('link[rel="apple-touch-icon"]')).to_have_attribute(
        "href", urls["apple_180"]
    )

    group.get_by_role("button", name="Use the built-in icon").click()
    expect(group.get_by_role("status")).to_have_text("The built-in icon is back.")
    manifest = admin.evaluate(
        "fetch('/manifest.webmanifest',{credentials:'omit'}).then(r=>r.json())"
    )
    assert [i["src"] for i in manifest["icons"]] == [
        "/icons/icon-192.png",
        "/icons/icon-512.png",
        "/icons/icon-maskable-512.png",
    ]
    # Past the browser's cache, which keeps the icon: it was served as immutable.
    gone = admin.evaluate(
        "u => fetch(u, {credentials: 'omit', cache: 'no-store'}).then(r => r.status)", srcs[0]
    )
    assert gone == 404


def test_rename_the_site_in_sensable(browser: Browser) -> None:
    """site-area.md criterion 8: an admin moves the name, time zone and location into Sensable and
    renames the site; another user's open page takes the new title, and the manifest the new name. Puts the
    name back; the area stays switched, and later tests read the name from `GET /site`."""
    viewer = login(browser, "family@example.com")
    expect(viewer.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    admin = login(browser, "you@example.com")
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    before = admin.evaluate("fetch('/api/v1/site').then(r=>r.json())")["name"]

    admin.goto(f"{BASE}/admin")
    section = admin.get_by_role("region", name="Site")
    naming = section.get_by_role("group", name="Name, time zone and location")
    naming.get_by_role("button", name="Manage name, time zone and location in Sensable").click()
    dialog = admin.get_by_role("dialog", name="Manage name, time zone and location in Sensable")
    expect(dialog).to_contain_text(f"Name: {before}")
    dialog.get_by_role("button", name="Switch").click()
    expect(site_status(section)).to_have_text(
        "The name, time zone and location are managed in Sensable now."
    )

    def rename(name: str) -> None:
        naming.get_by_label("Name", exact=True).fill(name)
        naming.get_by_role("button", name="Save name, time zone and location").click()
        expect(site_status(section)).to_have_text("Name, time zone and location saved.")

    rename("E2E Greenhouse")
    expect(viewer).to_have_title(re.compile(r"E2E Greenhouse$"), timeout=10000)
    expect(viewer.locator("a.brand")).to_have_text("E2E Greenhouse")
    manifest = viewer.evaluate(
        "fetch('/manifest.webmanifest',{credentials:'omit'}).then(r=>r.json())"
    )
    assert manifest["name"] == "E2E Greenhouse"
    section.screenshot(path=SHOTS / "site-area.png")

    rename(before)
    expect(viewer).to_have_title(re.compile(f"{re.escape(before)}$"), timeout=10000)
    viewer.context.close()
    admin.context.close()


def test_a_sunset_event_on_the_plug(browser: Browser) -> None:
    """scheduled-events.md criterion 14: with the site area in Sensable (the test above), an
    admin sets made-up coordinates, adds a sunset event on the plug through the form, sees its
    sentence and the Next line, removes it and clears the coordinates."""
    admin = login(browser, "you@example.com")
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    admin.goto(f"{BASE}/admin")
    section = admin.get_by_role("region", name="Site")
    naming = section.get_by_role("group", name="Name, time zone and location")

    def locate(latitude: str, longitude: str) -> None:
        naming.get_by_label("Latitude", exact=True).fill(latitude)
        naming.get_by_label("Longitude", exact=True).fill(longitude)
        naming.get_by_role("button", name="Save name, time zone and location").click()
        expect(site_status(section)).to_have_text("Name, time zone and location saved.")

    locate("40.5", "-90.5")
    devices = admin.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    admin.goto(f"{BASE}/devices/{plug}")
    rules = admin.get_by_role("region", name="Automation rules")
    rules.get_by_role("button", name="Add rules").click()
    rules.get_by_role("button", name="Add an event").click()
    event = rules.get_by_role("group", name="Event 1")
    event.get_by_label("Turn", exact=True).select_option("off")
    event.get_by_label("At", exact=True).select_option("sunset")
    rules.screenshot(path=SHOTS / "events-form.png")
    rules.get_by_role("button", name="Save").click()
    try:
        expect(rules.get_by_text("Off at sunset", exact=True)).to_be_visible(timeout=20000)
        expect(rules).to_contain_text(re.compile(r"Next: off (\w{3} )?at "))
        rules.screenshot(path=SHOTS / "events.png")
    finally:
        admin.once("dialog", lambda d: d.accept())
        rules.get_by_role("button", name="Remove all").click()
        expect(rules.get_by_text("No rules.")).to_be_visible()
        admin.goto(f"{BASE}/admin")
        locate("", "")
    admin.context.close()


def test_site_location_from_the_browser(browser: Browser) -> None:
    """site-location-from-browser.md criterion 7: with the area in Sensable (moved there by
    test_rename_the_site_in_sensable above), Chromium given a made-up position and leave to share
    it fills the fields rounded, and saving stores them; the page's Permissions-Policy, after
    Pomerium, lets the app ask. Clears the coordinates."""
    admin = login(
        browser,
        "you@example.com",
        geolocation={"latitude": 40.51234, "longitude": -90.49876},
        permissions=["geolocation"],
    )
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    admin.goto(f"{BASE}/admin")
    section = admin.get_by_role("region", name="Site")
    naming = section.get_by_role("group", name="Name, time zone and location")
    naming.get_by_role("button", name="Use this device's location").click()
    expect(site_status(section)).to_have_text(
        "Filled in from this device's location. Save to keep it."
    )
    expect(naming.get_by_label("Latitude", exact=True)).to_have_value("40.51")
    expect(naming.get_by_label("Longitude", exact=True)).to_have_value("-90.5")
    save = naming.get_by_role("button", name="Save name, time zone and location")

    def stored() -> tuple[object, object]:
        site = admin.evaluate(
            "fetch('/api/v1/site/settings',{headers:{Accept:'application/json'}}).then(r=>r.json())"
        )["site"]
        return site["latitude"], site["longitude"]

    save.click()
    try:
        expect(site_status(section)).to_have_text("Name, time zone and location saved.")
        assert stored() == (40.51, -90.5)
    finally:
        naming.get_by_label("Latitude", exact=True).fill("")
        naming.get_by_label("Longitude", exact=True).fill("")
        save.click()
        expect(naming.get_by_label("Latitude", exact=True)).to_have_value("")
        wait_until(
            admin,
            """async () => {
                const r = await fetch('/api/v1/site/settings', {headers: {Accept: 'application/json'}});
                return (await r.json()).site.latitude === null;
            }""",
        )
    policy = admin.evaluate("fetch('/').then(r => r.headers.get('permissions-policy'))")
    assert "geolocation=(self)" in policy, policy
    admin.context.close()


def test_units_and_retention_in_sensable(browser: Browser) -> None:
    """units-retention.md criterion 8: an admin moves the unit and retention into Sensable and
    changes the unit; another user with no unit of their own sees it. Shortening readings shows
    the deletion confirmation, and Cancel leaves it unsaved. Puts the unit back; the area stays
    switched, and later tests read the unit from `GET /site`."""
    viewer = login(browser, "family@example.com")
    expect(viewer.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    expect(viewer.locator("main")).to_contain_text("°C", timeout=20000)
    admin = login(browser, "you@example.com")
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)

    admin.goto(f"{BASE}/admin")
    section = admin.get_by_role("region", name="Site")
    group = section.get_by_role("group", name="Units and retention")
    group.get_by_role("button", name="Manage units and retention in Sensable").click()
    dialog = admin.get_by_role("dialog", name="Manage units and retention in Sensable")
    expect(dialog).to_contain_text("Temperature: Celsius")
    dialog.get_by_role("button", name="Switch").click()
    expect(group.get_by_role("status")).to_have_text(
        "The temperature unit and retention are managed in Sensable now."
    )
    readings = group.get_by_label("Readings (days)")
    kept = readings.input_value()

    def save_unit(unit: str) -> None:
        group.get_by_role("combobox").select_option(unit)
        group.get_by_role("button", name="Save units and retention").click()
        expect(group.get_by_role("status")).to_have_text("Units and retention saved.")

    save_unit("fahrenheit")
    expect(viewer.locator("main")).to_contain_text("°F", timeout=10000)
    expect(viewer.locator("main")).not_to_contain_text("°C")

    readings.fill("30")
    group.get_by_role("button", name="Save units and retention").click()
    deletion = admin.get_by_role("dialog", name="Delete stored data?")
    expect(deletion).to_contain_text(
        re.compile(
            r"This deletes about [\d,]+ raw messages and [\d,]+\s+readings within 10 minutes"
        )
    )
    expect(deletion).to_contain_text("Readings older than 30 days are gone")
    deletion.screenshot(path=SHOTS / "units-retention.png")
    deletion.get_by_role("button", name="Cancel").click()
    expect(deletion).to_be_hidden()
    expect(readings).to_have_value("30")
    in_force = admin.evaluate("fetch('/api/v1/site/settings').then(r=>r.json())")
    assert in_force["retention"]["readings"] == f"{kept}d"

    readings.fill(kept)
    save_unit("celsius")
    expect(viewer.locator("main")).to_contain_text("°C", timeout=10000)
    viewer.context.close()
    admin.context.close()


def test_manage_locations_last(browser: Browser) -> None:
    """ADR-0017 criteria 15 and 16, with Locations on the Administration page (admin-page.md
    criterion 12). The switch is one-way, so only the adoption test, which needs it, follows.

    Puts greenhouse_th back in Greenhouse before it ends, so the dashboard reads as it did.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.goto(f"{BASE}/admin")
    section = page.get_by_role("region", name="Locations")
    expect(section.get_by_text("[greenhouse]", exact=True)).to_be_visible()
    expect(section.get_by_role("button", name="Delete Greenhouse")).to_have_count(0)

    section.get_by_role("button", name="Manage locations in Sensable").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("one-way")
    expect(dialog).to_contain_text("3 locations")
    dialog.get_by_role("button", name="Switch").click()
    expect(section.get_by_role("status")).to_contain_text("Locations are managed in Sensable")

    section.get_by_label("New location").fill("Potting shed")
    section.get_by_role("button", name="Add location").click()
    expect(section.get_by_text("[potting-shed]", exact=True)).to_be_visible()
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
    page.goto(f"{BASE}/admin")
    page.get_by_role("button", name="Delete Potting shed").click()
    expect(section.get_by_text("[potting-shed]", exact=True)).to_have_count(0)


def test_adopt_a_joined_device(browser: Browser) -> None:
    """device-adoption.md criterion 11, and #56: a device that joins is set up from the
    Devices page, renamed in Zigbee2MQTT (the simulator) and placed. Runs after
    test_manage_locations_last, which puts locations in Sensable.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.goto(f"{BASE}/devices")
    pair = page.get_by_role("region", name="Pair devices")
    pair.get_by_role("button", name="Open joining").click()
    expect(pair.get_by_text("Joining open")).to_be_visible()

    sim("join", "potting", "SNZB-02WD")
    section = page.get_by_role("region", name="Set up devices")
    row = section.get_by_role("listitem").filter(has_text="SONOFF SNZB-02WD")
    expect(row).to_contain_text("Named by its address", timeout=20000)
    expect(row).to_contain_text("No location")
    ieee = re.search(r"0x[0-9a-f]{16}", row.inner_text())
    assert ieee, row.inner_text()
    pair.get_by_role("button", name="Close now").click()

    row.get_by_role("button", name=f"Set up {ieee[0]}").click()
    panel = section.get_by_role("region", name=f"Set up {ieee[0]}")
    expect(panel.get_by_role("heading", name=f"Set up {ieee[0]}")).to_be_focused()
    panel.get_by_label("Location").select_option(label="Greenhouse")
    expect(panel.get_by_role("status").filter(has_text="Greenhouse")).to_be_visible()
    panel.get_by_role("button", name="Rename", exact=True).click()
    panel.get_by_label("New name").fill("potting_th")
    panel.get_by_role("button", name="Rename", exact=True).click()
    panel = section.get_by_role("region", name="Set up potting_th")
    expect(panel).to_be_visible(timeout=20000)

    panel.get_by_role("button", name="Done").click()
    expect(section.get_by_role("status")).to_have_text("potting_th is set up.")
    expect(section.get_by_role("button", name="Set up potting_th")).to_have_count(0)
    expect(section.get_by_role("heading", name="Set up devices")).to_be_focused()

    # The greenhouse has a panel, so its devices are listed on its page rather than on the home
    # page (docs/specs/home-panels.md).
    page.goto(f"{BASE}/locations/greenhouse")
    greenhouse = page.get_by_role("region", name="Devices", exact=True)
    expect(greenhouse.get_by_text("potting_th")).to_be_visible(timeout=20000)


def test_rename_that_reorders_set_up_devices_keeps_focus(browser: Browser) -> None:
    """#128: renaming the first device in Set up devices to a name that sorts last moves its
    row, and focus stays on its Rename button. Runs after test_adopt_a_joined_device, whose
    row it would otherwise share a model with.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.goto(f"{BASE}/devices")
    pair = page.get_by_role("region", name="Pair devices")
    pair.get_by_role("button", name="Open joining").click()
    expect(pair.get_by_text("Joining open")).to_be_visible()
    for seed in ("focus-a", "focus-b", "focus-c"):
        sim("join", seed, "SNZB-02WD")
    section = page.get_by_role("region", name="Set up devices")
    joined = section.get_by_role("listitem").filter(has_text="Named by its address")
    expect(joined).to_have_count(3, timeout=20000)
    pair.get_by_role("button", name="Close now").click()

    rows = section.get_by_role("listitem")
    first = re.search(r"0x[0-9a-f]{16}", rows.first.inner_text())
    assert first, rows.first.inner_text()
    rows.first.get_by_role("button", name=f"Set up {first[0]}").click()
    panel = section.get_by_role("region", name=f"Set up {first[0]}")
    panel.get_by_role("button", name="Rename", exact=True).click()
    panel.get_by_label("New name").fill("zz_focus")
    panel.get_by_role("button", name="Rename", exact=True).click()

    expect(rows.last.get_by_role("region", name="Set up zz_focus")).to_be_visible(timeout=20000)
    panel = section.get_by_role("region", name="Set up zz_focus")
    expect(panel.get_by_role("button", name="Rename", exact=True)).to_be_focused()


def test_reinterview_and_reconfigure(browser: Browser) -> None:
    """maintenance-tracking.md criterion 17: an admin re-interviews and reconfigures the plug on
    its page against the simulator and sees each outcome there, then the re-interview's error
    once the plug is offline. On the Devices page the plug's row shows that error, then
    a new re-interview while it runs and once it has ended. Leaves the plug online.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    page.goto(f"{BASE}/devices/{plug['id']}")

    status = page.get_by_role("status").filter(has_text=re.compile("interview|configur", re.I))
    reinterview = page.get_by_role("button", name="Re-interview")
    reinterview.click()
    # The simulator takes 2 s to interview; its configure answers at once.
    expect(page.get_by_text("Re-interviewed Greenhouse outlet.", exact=True)).to_be_visible(
        timeout=20000
    )
    expect(reinterview).to_be_focused()

    reconfigure = page.get_by_role("button", name="Reconfigure")
    reconfigure.click()
    expect(page.get_by_text("Reconfigured Greenhouse outlet.", exact=True)).to_be_visible(
        timeout=20000
    )
    expect(reconfigure).to_be_focused()
    expect(status).to_have_count(1)

    sim("offline", "greenhouse_plug")
    address = plug["id"].removeprefix("zigbee:")  # as Zigbee2MQTT names it
    try:
        reinterview.click()
        failed = (
            "Re-interview of Greenhouse outlet failed: Zigbee2MQTT: Interview of "
            f"'greenhouse_plug' ({address}) failed:"
        )
        expect(status).to_contain_text(failed, timeout=20000)
        expect(page.get_by_role("alert")).to_have_count(0)
    finally:
        sim("online", "greenhouse_plug")

    page.goto(f"{BASE}/devices")
    row = page.get_by_role("listitem").filter(
        has=page.get_by_role("button", name="Set up Greenhouse outlet")
    )
    expect(row).to_contain_text(
        f"Re-interview failed: Zigbee2MQTT: Interview of 'greenhouse_plug' ({address}) failed:",
        timeout=20000,
    )
    sent = page.evaluate(
        "id => fetch(`/api/v1/transports/zigbee2mqtt/devices/${encodeURIComponent(id)}/interview`, "
        "{method: 'POST', "
        "headers: {Accept: 'application/json', 'X-Requested-With': 'sensable'}}).then(r => r.status)",
        plug["id"],
    )
    assert sent == 202
    expect(row).to_contain_text("Re-interviewing…")
    expect(row).to_contain_text("Re-interviewed.", timeout=20000)


def test_firmware_update(browser: Browser) -> None:
    """firmware-updates.md criterion 12 (Behaviors 22 and 23): an admin turns firmware updates
    on, checks and updates the simulated plug from its page and sees the progress and "Update
    finished"; a viewer sees the status and no controls, and the header pill takes them to the
    Firmware section. Moves features into Sensable, which keeps their values."""
    admin = login(browser, "you@example.com")
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = admin.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    page_url = f"{BASE}/devices/{plug['id']}"

    viewer = login(browser, "family@example.com")
    viewer.goto(page_url)
    section = viewer.get_by_role("region", name="Firmware")
    expect(section).to_contain_text("Update available", timeout=20000)
    expect(section).to_contain_text("1")
    expect(section.get_by_role("button")).to_have_count(0)
    # Behavior 22: the header pill links to the section, whose heading the sticky top bar does
    # not cover, at a desktop's width and a phone's.
    for width, height in ((1280, 800), (390, 844)):
        viewer.set_viewport_size({"width": width, "height": height})
        viewer.goto(page_url)
        pill = viewer.get_by_role("link", name="Update available")
        expect(pill).to_have_css("text-decoration-line", "none")
        pill.click()
        expect(viewer).to_have_url(f"{page_url}#fw")
        heading = viewer.get_by_role("heading", name="Firmware")
        expect(heading).to_be_in_viewport()
        top = heading.evaluate("h => h.getBoundingClientRect().top")
        bar = viewer.evaluate("document.querySelector('.top').getBoundingClientRect().bottom")
        assert top >= bar, f"at {width}px the heading's top {top} is under the bar's bottom {bar}"

    admin.goto(f"{BASE}/admin")
    features = admin.get_by_role("region", name="Features")
    features.get_by_role("button", name="Manage features in Sensable").click()
    admin.get_by_role("button", name="Switch").click()
    switch = features.get_by_role("checkbox", name="Firmware updates")
    expect(switch).not_to_be_checked(timeout=20000)
    switch.check()
    expect(switch).to_be_checked()

    admin.goto(page_url)
    section = admin.get_by_role("region", name="Firmware")
    status = section.get_by_role("status")
    section.get_by_role("button", name="Check for update").click()
    expect(status).to_have_text("Check: update available", timeout=20000)

    section.get_by_role("button", name="Update firmware").click()
    dialog = admin.get_by_role("dialog")
    expect(dialog).to_contain_text("Update the firmware of Greenhouse outlet from 1 to 2?")
    dialog.get_by_role("button", name="Update").click()
    expect(status).to_be_focused()
    # The simulator takes 6 s, reporting its progress as it goes.
    expect(admin.get_by_text(re.compile(r"^Updating: \d+%"))).to_be_visible(timeout=20000)
    expect(status).to_have_text("Update finished", timeout=30000)
    expect(section).to_contain_text("Up to date", timeout=20000)
    expect(viewer.get_by_role("region", name="Firmware")).to_contain_text("Up to date")


def test_navigation_stays_in_view(browser: Browser) -> None:
    """devices-page.md criterion 8: in the top bar on a wide screen, at the bottom on a phone,
    one row down to 320 px with the Alerts count. Runs before test_manage_alerts_last, which
    changes the alert rules the offline plug fires.
    """
    page = login(browser, "you@example.com", viewport={"width": 1280, "height": 800})
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.goto(f"{BASE}/admin")
    expect(page.get_by_role("region", name="Locations")).to_be_visible()
    nav = page.get_by_role("navigation", name="Main")
    links = nav.get_by_role("link")
    devices = nav.get_by_role("link", name="Devices")
    count = nav.get_by_label(re.compile(r"\d+ active$"))

    def boxes() -> list[dict[str, float]]:
        return [b for b in (link.bounding_box() for link in links.all()) if b]

    def targets_are_large_enough() -> None:
        for b in boxes():
            assert b["width"] >= 44 and b["height"] >= 44, b

    sim("offline", "greenhouse_plug")
    try:
        expect(count).to_be_visible(timeout=15000)
        expect(links).to_have_count(5)

        # Wide: in the banner, and still in view at the bottom of a long page.
        expect(page.get_by_role("banner").get_by_role("navigation", name="Main")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollHeight > window.innerHeight")
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        expect(devices).to_be_in_viewport()
        targets_are_large_enough()

        # At the breakpoint, a long site name does not push the navigation to a second line.
        page.set_viewport_size({"width": 900, "height": 800})
        page.evaluate(
            "document.querySelector('a.brand').textContent = 'Long site name. '.repeat(5)"
        )
        brand = page.locator("a.brand").bounding_box()
        bar = nav.bounding_box()
        banner = page.get_by_role("banner").bounding_box()
        assert brand and bar and banner
        middle = lambda b: b["y"] + b["height"] / 2  # noqa: E731
        assert abs(middle(bar) - middle(brand)) <= 4, (bar, brand)
        assert banner["height"] <= 80, banner
        targets_are_large_enough()

        # A phone: a bar at the bottom of the window.
        page.reload()
        expect(count).to_be_visible(timeout=15000)
        page.set_viewport_size({"width": 390, "height": 844})
        bar = nav.bounding_box()
        assert bar and abs(bar["y"] + bar["height"] - 844) <= 1, bar
        targets_are_large_enough()

        # Phones down to the narrowest: five links and a two-digit count in one row, no label
        # overflowing its link. The count's text is set here; the test checks layout.
        count.evaluate("el => (el.textContent = '12')")
        for width in (412, 320):
            page.set_viewport_size({"width": width, "height": 640})
            row = boxes()
            assert len({round(b["y"]) for b in row}) == 1, (width, row)
            assert row[-1]["x"] + row[-1]["width"] <= width, (width, row)
            assert all(b["height"] <= 56 for b in row), (width, row)
            assert links.evaluate_all("els => els.every((a) => a.scrollWidth <= a.clientWidth)"), (
                width
            )
            alerts = nav.get_by_role("link", name=re.compile("^Alerts")).bounding_box()
            badge = count.bounding_box()
            assert alerts and badge
            assert (
                alerts["x"] <= badge["x"]
                and badge["x"] + badge["width"] <= alerts["x"] + alerts["width"]
            ), (width, alerts, badge)
            assert (
                alerts["y"] <= badge["y"]
                and badge["y"] + badge["height"] <= alerts["y"] + alerts["height"]
            ), (width, alerts, badge)
            targets_are_large_enough()
    finally:
        sim("online", "greenhouse_plug")

    # The keyboard reaches the navigation straight after the site name.
    page.set_viewport_size({"width": 1280, "height": 800})
    page.get_by_role("link", name="Skip to content").focus()
    page.keyboard.press("Tab")
    expect(page.locator("a.brand")).to_be_focused()
    page.keyboard.press("Tab")
    expect(nav.get_by_role("link", name="Home")).to_be_focused()


OVERFLOWING = """() => {
  const out = [];
  const name = (el) =>
    el.tagName.toLowerCase() + (el.id ? `#${el.id}` : '') + `.${[...el.classList].join('.')}`;
  // Text for screen readers only sits in a 1 px box that clips it on purpose.
  const all = [...document.querySelectorAll('body *')].filter((el) => !el.closest('.sr-only'));
  // The deepest elements past a box's right edge, which is where the width comes from.
  const past = (box, edge) => {
    const over = all.filter((el) => box.contains(el) && el.getBoundingClientRect().right > edge + 1);
    const leaves = over.filter((el) => !over.some((o) => o !== el && el.contains(o)));
    return leaves.slice(0, 3).map((el) => `${name(el)} ${el.getBoundingClientRect().width}`);
  };
  const root = document.documentElement;
  if (root.scrollWidth > root.clientWidth) {
    const from = past(document.body, root.clientWidth).join(', ');
    out.push(`page ${root.scrollWidth} > ${root.clientWidth}, from ${from}`);
  }
  for (const el of all) {
    const s = getComputedStyle(el);
    if (['inline', 'contents', 'none'].includes(s.display) || s.overflowX !== 'visible') continue;
    if (el.scrollWidth > el.clientWidth + 1) {
      const edge = el.getBoundingClientRect().left + el.clientLeft + el.clientWidth;
      out.push(`${name(el)} ${el.scrollWidth} > ${el.clientWidth}, from ${past(el, edge).join(', ')}`);
    }
  }
  return out;
}"""


def test_no_box_overflows_on_a_phone(browser: Browser) -> None:
    """Issue #309 (CONTRIBUTING, UI): at 360 px no box's content runs past its edge and the page
    does not scroll sideways, with the plug's `update` state shown as JSON and the outdoor
    sensor's label one unbroken word; pages with charts are checked again after the window
    narrows from 1280 px. Sets that label back afterwards."""
    page = login(browser, "you@example.com", viewport={"width": 360, "height": 740})
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    plug = next(d for d in devices["items"] if d["friendly_name"] == "greenhouse_plug")
    outdoor = next(d for d in devices["items"] if d["friendly_name"] == "outdoor_th")
    long_label = "Outdoor" + "_ambient" * 6

    # The page's own API requests in flight, all but the live-update stream, so each page is
    # checked once every section has its data rather than while one is still empty.
    loading: set[Request] = set()

    def started(request: Request) -> None:
        if "/api/v1/" in request.url and not request.url.endswith("/api/v1/events"):
            loading.add(request)

    def ended(request: Request) -> None:
        loading.discard(request)

    page.on("request", started)
    page.on("requestfinished", ended)
    page.on("requestfailed", ended)

    def settled() -> None:
        quiet = 0
        for _ in range(200):
            quiet = quiet + 1 if not loading else 0
            if quiet == 5:
                return
            page.wait_for_timeout(100)
        raise AssertionError(f"requests still loading: {[r.url for r in loading]}")

    def relabel(text: str) -> None:
        page.goto(f"{BASE}/devices/{outdoor['id']}")
        page.get_by_label("Label", exact=True).fill(text)
        page.get_by_role("button", name="Save label").click()
        expect(page.get_by_role("status").filter(has_text="Label saved.")).to_be_visible()

    try:
        relabel(long_label)
        # Each page with something only its data renders, then no request left in flight.
        device = f"/devices/{plug['id']}"
        pages = {
            "/": [page.get_by_role("heading", name=long_label), page.locator(".uplot").first],
            "/devices": [page.get_by_text(long_label).first],
            device: [page.get_by_text("installed_version"), page.locator(".uplot").first],
            "/alerts": [page.get_by_role("heading", name="History")],
            "/settings": [page.get_by_role("heading", name="About")],
            "/admin": [page.get_by_role("region", name="Locations")],
        }
        overflowing = {}
        for path, ready in pages.items():
            page.goto(BASE + path)
            for shown in ready:
                expect(shown).to_be_visible(timeout=20000)
            settled()
            overflowing[path] = page.evaluate(OVERFLOWING)
            if path in ("/", device):
                # A chart sizes itself to its box, so a box it widened must still shrink.
                page.set_viewport_size({"width": 1280, "height": 740})
                page.wait_for_function("() => document.querySelector('.uplot').offsetWidth > 400")
                page.set_viewport_size({"width": 360, "height": 740})
                page.wait_for_timeout(500)  # ResizeObserver callbacks, then layout
                overflowing[f"{path} narrowed"] = page.evaluate(OVERFLOWING)
        failed = "\n".join(f"{at}: {found}" for at, found in overflowing.items() if found)
        assert not failed, failed
    finally:
        relabel(outdoor["stored_label"] or "")


def test_manage_alerts_last(browser: Browser) -> None:
    """alerts-switch.md criterion 12: an admin switches alerts to Sensable, adds a rule with three
    levels, sees it fire and escalate on simulated readings, and deletes it; alerts-ack.md
    criterion 8: in between, acknowledges the alert for an hour, sees it unacknowledged on a page
    whose clock has passed the hour, and withdraws it;
    alerts-per-device.md criterion 10: then gives greenhouse_th its own levels, which ease the
    alert, turns its alerts off, which ends it, and back on, which fires it again on the next
    reading; alerts-ack.md criterion 9: last, the acknowledged alert leaves the home page's
    banner, and the Alerts page, reached without a reload, no longer lists it once its rule is
    deleted. The switch is one-way, so this runs last. Leaves greenhouse_th reporting its
    simulated values."""
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    page.goto(f"{BASE}/admin")
    section = page.get_by_role("region", name="Alerts")
    section.get_by_role("button", name="Manage alerts in Sensable").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("one-way")
    expect(dialog).to_contain_text("Greenhouse too cold")
    dialog.get_by_role("button", name="Switch").click()
    expect(section.get_by_role("status")).to_contain_text("Alerts are managed in Sensable")
    expect(section.get_by_role("group", name="Device offline")).to_be_visible()
    # automation-not-followed.md criterion 11: its group saves with the other settings.
    not_followed = section.get_by_role("group", name="Device not following its automation")
    not_followed.get_by_label("After").fill("15m")
    section.get_by_role("button", name="Save alert settings").click()
    expect(section.get_by_role("status")).to_contain_text("Alert settings saved.")
    saved = page.evaluate(
        "fetch('/api/v1/alerts/settings',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    assert saved["not_followed"] == {"on": True, "severity": "warning", "after": "15m"}

    devices = page.evaluate(
        "fetch('/api/v1/devices',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    th = next(d["id"] for d in devices["items"] if d["friendly_name"] == "greenhouse_th")
    section.get_by_role("button", name="Add rule").click()
    form = section.get_by_role("form", name="Add rule")
    form.get_by_label("Name").fill("E2E heat")
    form.get_by_label("Device").select_option(value=th)
    form.get_by_label("Property").fill("temperature")
    form.get_by_role("checkbox", name="Info").check()
    form.get_by_label("Info value").fill("40")
    form.get_by_label("Warning value").fill("45")
    form.get_by_role("checkbox", name="Critical").check()
    form.get_by_label("Critical value").fill("50")
    form.get_by_label("Hysteresis").fill("1")
    form.get_by_role("button", name="Save rule").click()
    expect(section.get_by_role("status")).to_contain_text("Rule E2E heat saved.")

    try:
        sim("set", "greenhouse_th", "temperature", "42")
        page.goto(f"{BASE}/alerts")
        active = page.get_by_role("listitem").filter(has_text="E2E heat")
        expect(active.first).to_contain_text("info", timeout=20000)
        sim("set", "greenhouse_th", "temperature", "52")
        expect(page.get_by_text("E2E heat: now critical")).to_be_visible(timeout=20000)
        page.screenshot(path=SHOTS / "alerts-levels.png", full_page=True)

        alert = active.first
        alert.get_by_role("combobox", name="For how long to acknowledge E2E heat").select_option(
            label="1 hour"
        )
        alert.get_by_role("button", name="Acknowledge E2E heat").click()
        expect(alert).to_contain_text("Acknowledged")
        expect(alert).to_contain_text(", until")
        page.screenshot(path=SHOTS / "alerts-acknowledged.png", full_page=True)
        # alerts-ack.md, Behavior 7: on a page whose clock passes the hour, the alert shows as not
        # acknowledged at the page's next tick (#185).
        later = login(browser, "you@example.com")
        later.clock.install()
        later.goto(f"{BASE}/alerts")
        acked = later.get_by_role("listitem").filter(has_text="E2E heat").filter(has_text="Since")
        expect(acked).to_contain_text("Acknowledged", timeout=20000)
        later.clock.fast_forward("01:01:00")
        expect(acked.get_by_role("button", name="Acknowledge E2E heat")).to_be_visible()
        expect(acked).not_to_contain_text("Acknowledged")
        later.context.close()
        alert.get_by_role("button", name="Withdraw acknowledgement of E2E heat").click()
        expect(alert.get_by_role("button", name="Acknowledge E2E heat")).to_be_visible()
        expect(alert).not_to_contain_text("Acknowledged")

        page.goto(f"{BASE}/devices/{th}")
        own = page.get_by_role("group", name="E2E heat")
        expect(own).to_contain_text("Site: info above 40, warning above 45, critical above 50")
        own.get_by_label("Own setting for this device").check()
        own.get_by_label("Critical value").fill("60")
        own.get_by_role("button", name="Save").click()
        expect(page.get_by_text("Saved E2E heat.")).to_be_visible()
        page.screenshot(path=SHOTS / "device-alerts.png", full_page=True)
        page.goto(f"{BASE}/alerts")
        expect(page.get_by_text("E2E heat: now warning")).to_be_visible(timeout=20000)
        page.goto(f"{BASE}/devices/{th}")
        page.get_by_label("Raise alerts for this device").uncheck()
        expect(page.get_by_text("Alerts are off for")).to_be_visible()
        page.goto(f"{BASE}/alerts")
        resolved = page.get_by_text("Resolved: E2E heat")
        expect(resolved).to_have_count(1, timeout=20000)
        page.goto(f"{BASE}/devices/{th}")
        page.get_by_label("Raise alerts for this device").check()
        expect(page.get_by_text("Alerts are on for")).to_be_visible()
        sim("set", "greenhouse_th", "temperature", "52")  # the next reading fires it again
        page.goto(f"{BASE}/alerts")
        firing = active.filter(has_text="Since")
        expect(firing).to_have_count(1, timeout=20000)
        expect(firing).to_contain_text("warning")
        nav = page.get_by_role("navigation", name="Main")
        banner = page.locator("a.banner").filter(has_text="E2E heat")
        nav.get_by_role("link", name="Home").click()
        expect(banner).to_have_count(1, timeout=20000)
        # alerts-ack.md, Behavior 7: acknowledging takes it off the home page, not the Alerts page.
        nav.get_by_role("link", name="Alerts").click()
        firing.get_by_role("button", name="Acknowledge E2E heat").click()
        expect(firing).to_contain_text("Acknowledged")
        nav.get_by_role("link", name="Home").click()
        expect(banner).to_have_count(0)
        page.screenshot(path=SHOTS / "home-acknowledged.png", full_page=True)

        nav.get_by_role("link", name="Admin").click()
        section.get_by_role("button", name="Delete E2E heat").click()
        page.get_by_role("dialog").get_by_role("button", name="Delete").click()
        expect(section.get_by_role("status")).to_contain_text("Rule E2E heat deleted.")
        # The page, never reloaded since the rule was deleted, no longer lists its alert.
        nav.get_by_role("link", name="Alerts").click()
        expect(resolved).to_have_count(2, timeout=20000)
        expect(firing).to_have_count(0)
        page.goto(f"{BASE}/alerts")
        expect(resolved).to_have_count(2, timeout=20000)
        expect(
            page.get_by_role("listitem").filter(has_text="E2E heat").filter(has_text="Since")
        ).to_have_count(0)
    finally:
        sim("clear", "greenhouse_th")


def test_manage_users_last(browser: Browser) -> None:
    """docs/specs/users-in-zbui.md criterion 9: an admin switches users into Sensable and adds a
    viewer after confirming; the viewer signs in through Pomerium once the renderer has rewritten
    its config, sees the dashboard but not the Admin page; once removed, they are refused. The
    switch is one-way, so this runs last."""
    new = "newviewer@example.com"
    admin = login(browser, "you@example.com")
    expect(admin.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    admin.goto(f"{BASE}/admin")
    section = admin.get_by_role("region", name="Users")
    section.get_by_role("button", name="Manage users in Sensable").click()
    dialog = admin.get_by_role("dialog")
    expect(dialog).to_contain_text("family@example.com: viewer")
    expect(dialog).to_contain_text("one-way")
    dialog.get_by_role("button", name="Switch").click()
    expect(section.get_by_role("status")).to_contain_text("managed in Sensable now")
    expect(section.get_by_text("Admins are added on the host.")).to_be_visible()

    section.get_by_label("Email").fill(new)
    section.get_by_role("button", name="Add user").click()
    dialog = admin.get_by_role("dialog")
    expect(dialog).to_contain_text(f"{new} will be able to sign in")
    dialog.get_by_role("button", name="Add user").click()
    expect(section.get_by_role("status")).to_have_text(f"Added {new}.")
    section.screenshot(path=SHOTS / "users.png")

    # Pomerium refuses the address until the renderer has written it and Pomerium reloaded.
    viewer = browser.new_context().new_page()
    viewer.goto(f"{IDP}/_test/set-email?email={new}")
    for _ in range(30):
        response = viewer.goto(BASE + "/")
        if response is not None and response.status == 200:
            break
        viewer.wait_for_timeout(1000)
    else:
        pytest.fail(f"{new} was not let in within 30 s of being added")
    expect(viewer.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    expect(viewer.get_by_role("link", name="Admin")).to_have_count(0)
    viewer.goto(f"{BASE}/admin")
    expect(viewer.get_by_text("Administration is for admins.")).to_be_visible()

    section.get_by_role("button", name=f"Remove {new}").click()
    dialog = admin.get_by_role("dialog")
    expect(dialog).to_contain_text("will no longer be able to sign in")
    dialog.get_by_role("button", name="Remove").click()
    expect(section.get_by_role("status")).to_have_text(f"Removed {new}.")
    # The app refuses at once; Pomerium follows once it has reloaded.
    status = viewer.evaluate(
        "fetch('/api/v1/site',{headers:{Accept:'application/json'}}).then(r=>r.status)"
    )
    assert status == 403
    for _ in range(30):
        response = viewer.goto(BASE + "/")
        if response is not None and response.status == 403:
            break
        viewer.wait_for_timeout(1000)
    else:
        pytest.fail(f"Pomerium still let {new} in 30 s after the removal")


def test_cutover_preserves_session_and_resumes_sse(browser: Browser) -> None:
    """docs/specs/blue-green-standup.md criteria 6 and 7, through the real ingress.

    6: a logged-in session survives a cutover; a read issued after the cutover returns 2xx on the
    same `_sensable` cookie that was set before it (reads may 503 during the brief pause). 7: a held
    `/api/v1/events` stream ends when the old color demotes and then resumes with live events from the
    new color on the client's own retry, by either path the app's client takes: the native retry or
    reopening a closed stream. The clean-end-not-503 nuance is a unit concern (the app ends
    the stream through the bus; security 503s non-events), and from the browser both surface as an
    EventSource error, so this asserts the observable end-then-resume. Runs last and cuts back to blue
    so the Pomerium reload checks in run.sh run on blue as before.
    """
    page = login(browser, "you@example.com")
    expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
    me = page.evaluate(
        "fetch('/api/v1/me',{headers:{Accept:'application/json'}}).then(r=>r.json())"
    )
    assert me["email"] == "you@example.com"  # authenticated on the cookie set before the cutover

    # An independent SSE probe on the same authenticated origin, tracking opens, errors and messages
    # across every stream it opens. The stream sends named events (event: state, availability, ...;
    # see api/routes.py events and web/src/lib/state.svelte.ts), so onmessage never fires; listen for
    # the named types instead. A retry that reaches the parked old color gets a 503, which closes an
    # EventSource for good, so the probe reopens a closed stream on reconnect()'s cadence in
    # state.svelte.ts: once /api/v1/me answers 2xx, otherwise again 10 s later.
    page.evaluate(
        """() => {
            window.__sse = {opened: 0, errors: 0, messages: 0, mark: 0};
            const open = () => {
                const es = new EventSource('/api/v1/events');
                window.__es = es;
                es.onopen = () => { window.__sse.opened++; };
                es.onerror = () => {
                    window.__sse.errors++;
                    if (es.readyState === EventSource.CLOSED) void reopen();
                };
                for (const t of ['state', 'availability', 'command', 'remote-setting']) {
                    es.addEventListener(t, () => { window.__sse.messages++; });
                }
            };
            const reopen = async () => {
                const r = await fetch('/api/v1/me', {headers: {Accept: 'application/json'}})
                    .catch(() => null);
                if (r && r.ok) open();
                else setTimeout(() => void reopen(), 10000);
            };
            open();
        }"""
    )
    page.wait_for_function(
        "() => window.__sse.opened >= 1 && window.__sse.messages >= 1", timeout=30000
    )

    # Stand up the idle color and cut over to it. sensable() blocks until the switch completes.
    sensable("standup", "green")
    sensable("cutover", "green")

    # Criterion 6: the session survives; a read returns 200 on the same cookie once the pause ends.
    wait_until(
        page,
        """async () => {
            const r = await fetch('/api/v1/me', {headers: {Accept: 'application/json'}});
            if (r.status !== 200) return false;
            return (await r.json()).email === 'you@example.com';
        }""",
        timeout=30,
    )

    # Criterion 7: the held stream ended (old color demoted), then resumed with fresh live events from
    # the new color. Mark the message count once the cutover has settled, then require more after it.
    page.wait_for_function("() => window.__sse.errors >= 1", timeout=40000)
    page.evaluate("() => { window.__sse.mark = window.__sse.messages; }")
    page.wait_for_function("() => window.__sse.messages > window.__sse.mark", timeout=60000)

    page.evaluate("() => window.__es && window.__es.close()")
    sensable("cutover", "blue")  # restore for the Pomerium checks that follow in run.sh
