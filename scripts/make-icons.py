#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Render web/icon.svg into the PWA icon set (needs playwright + pillow; dev-only)."""

import io
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SVG = (ROOT / "web" / "icon.svg").read_text()
OUT = ROOT / "web" / "public"


def render(page, size: int, svg: str, bg: str = "transparent") -> Image.Image:
    page.set_viewport_size({"width": size, "height": size})
    page.set_content(
        f'<html><body style="margin:0;background:{bg}">'
        f'<div style="width:{size}px;height:{size}px">{svg}</div></body></html>'
    )
    return Image.open(io.BytesIO(page.screenshot(omit_background=bg == "transparent")))


with sync_playwright() as p:
    # Set CHROMIUM to use a preinstalled browser instead of `playwright install`.
    import os

    page = p.chromium.launch(executable_path=os.environ.get("CHROMIUM")).new_page()
    for size, name in [
        (192, "icon-192.png"),
        (512, "icon-512.png"),
        (180, "apple-touch-icon.png"),
    ]:
        render(page, size, SVG).save(OUT / "icons" / name)
    # Maskable: full-bleed background, artwork inside the 80% safe zone.
    inner = SVG.replace('<rect width="512" height="512" rx="112" fill="#0f1416"/>', "")
    masked = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
        f'<rect width="512" height="512" fill="#0f1416"/>'
        f'<g transform="translate(76.8 76.8) scale(0.7)">{inner}</g></svg>'
    )
    render(page, 512, masked).save(OUT / "icons" / "icon-maskable-512.png")
    # Android status-bar badge: white silhouette on transparent.
    badge = (
        SVG.replace('fill="#0f1416"', 'fill="none"')
        .replace("#5fd3a8", "#ffffff")
        .replace("#e8eeeb", "#ffffff")
    )
    render(page, 72, badge).save(OUT / "icons" / "badge-72.png")
    ico = render(page, 64, SVG)
    ico.save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
print("icons written to web/public")
