# SPDX-License-Identifier: Apache-2.0
"""What a failing e2e test leaves behind: for every page the test opened, its URL, visible text,
console (where Chromium also logs a request that failed or answered an error status), page errors
and, on the app's own origin, the device list the API returns. It goes into the failure's report,
so it reaches whatever log holds the run, since run.sh deletes its working copy on exit (#286)."""

from __future__ import annotations

import json
import os
from collections.abc import Generator
from pathlib import Path
from typing import Any, cast

import pytest
from playwright.sync_api import Browser, BrowserContext, Page

BASE = "https://sensable.localhost"
# Where run.sh asks for a failure's screenshots, outside the working copy it deletes. A run in a
# clone that is itself removed afterwards, as merge-queue's is, keeps only the report's text.
FAILURES = os.environ.get("E2E_FAILURES")
TEXT_LIMIT = 4000
LAST = 40
# Bounds the text read, the screenshot and, while the page's script still runs, the device fetch.
WAIT_MS = 10000

_BEFORE = pytest.StashKey[set[int]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Function) -> Generator[None, None, None]:
    # The browser is shared across the session and most tests leave their contexts open, so only
    # the contexts a test opens are its own.
    browser = cast("Browser | None", item.funcargs.get("browser"))
    item.stash[_BEFORE] = {id(c) for c in browser.contexts} if browser else set()
    return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Function, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    browser = cast("Browser | None", item.funcargs.get("browser"))
    if report.when == "call" and report.failed and browser is not None:
        before = item.stash.get(_BEFORE, set())
        report.sections.append(("e2e diagnostics", _diagnostics(browser, before, item.name)))
    return report


def _diagnostics(browser: Browser, before: set[int], test: str) -> str:
    contexts: list[BrowserContext] = [c for c in browser.contexts if id(c) not in before]
    if not contexts:
        return "the test opened no browser context"
    out: list[str] = []
    n = 0
    for c in contexts:
        for page in c.pages:
            n += 1
            out.append(f"=== page {n}")
            out.extend(_page(page, f"{test}-{n}"))
    return "\n".join(out)


def _page(page: Page, name: str) -> list[str]:
    # A step that cannot be gathered says so in the report and the rest still are: an exception
    # here would replace the test's own failure with this hook's.
    lines: list[str] = []

    def step(label: str, fn: Any) -> None:
        try:
            lines.extend(fn())
        except Exception as exc:
            lines.append(f"{label}: could not be read: {exc!r}")

    step("url", lambda: [f"url: {page.url}"])
    if FAILURES:
        step("screenshot", lambda: _screenshot(page, Path(FAILURES) / f"{name}.png"))
    else:
        lines.append("screenshot: none taken, E2E_FAILURES is unset")
    step("text", lambda: ["text:", _text(page)])
    step(
        "console",
        lambda: [f"console {m.type}: {m.text}" for m in page.console_messages()[-LAST:]],
    )
    step("errors", lambda: [f"page error: {e}" for e in page.page_errors()[-LAST:]])
    if page.url.startswith(BASE + "/"):
        step("devices", lambda: _devices(page))
    return lines


def _screenshot(page: Page, path: Path) -> list[str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=path, full_page=True, timeout=WAIT_MS)
    return [f"screenshot: {path}"]


def _text(page: Page) -> str:
    text = page.locator("body").inner_text(timeout=WAIT_MS)
    return text if len(text) <= TEXT_LIMIT else text[:TEXT_LIMIT] + "\n[...]"


def _devices(page: Page) -> list[str]:
    status, body = page.evaluate(
        "ms => fetch('/api/v1/devices?limit=500',"
        "{headers:{Accept:'application/json'},signal:AbortSignal.timeout(ms)})"
        ".then(async r => [r.status, await r.text()])",
        WAIT_MS,
    )
    if status != 200:
        return [f"devices: GET /api/v1/devices answered {status}: {body[:500]}"]
    items = json.loads(body)["items"]
    return [f"devices ({len(items)}):"] + [
        f"  {d['friendly_name']}: label={d['label']!r} "
        f"location={(d['location'] or {}).get('id')} availability={d['availability']} "
        f"last_seen={d['last_seen']}"
        for d in items
    ]
