# SPDX-License-Identifier: Apache-2.0
"""Admin-set app icons (docs/specs/app-icons.md)."""

from __future__ import annotations

import base64
import hashlib
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable.config import Settings
from sensable.storage.tables import audit_log

from .test_site_settings import ADMIN, H, published, stack, svc

URL = "/api/v1/site/icons"
SIZES = {"icon_192": 192, "icon_512": 512, "maskable_512": 512, "apple_180": 180}
BUILT_IN = {
    "icon_192": "/icons/icon-192.png",
    "icon_512": "/icons/icon-512.png",
    "maskable_512": "/icons/icon-maskable-512.png",
    "apple_180": "/icons/apple-touch-icon.png",
}
CAP = 512 * 1024


def png(width: int, height: int, rgb: tuple[int, int, int] = (200, 30, 30)) -> bytes:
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


def icons(rgb: tuple[int, int, int] = (200, 30, 30)) -> dict[str, bytes]:
    return {name: png(size, size, rgb) for name, size in SIZES.items()}


def body(raw: dict[str, bytes]) -> dict[str, str]:
    return {name: base64.b64encode(data).decode() for name, data in raw.items()}


def url(name: str, data: bytes) -> str:
    return f"/icons/site/{name}-{hashlib.sha256(data).hexdigest()[:16]}.png"


def urls(raw: dict[str, bytes]) -> dict[str, str]:
    return {name: url(name, data) for name, data in raw.items()}


def put(c: TestClient, payload: Any, user: str = ADMIN) -> Any:
    return c.put(URL, json=payload, headers={**H, "X-Test-User": user})


def delete(c: TestClient, user: str = ADMIN) -> Any:
    return c.delete(URL, headers={**H, "X-Test-User": user})


def audits(c: TestClient) -> list[tuple[str, str, str | None, Any]]:
    async def rows() -> list[tuple[str, str, str | None, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            res = await conn.execute(
                select(audit_log)
                .where(audit_log.c.action == "site_settings.icons")
                .order_by(audit_log.c.id)
            )
            return [(r.actor, r.action, r.target, r.detail) for r in res]

    return c.portal.call(rows)  # type: ignore[union-attr,no-any-return]


def stored(c: TestClient) -> dict[str, bytes]:
    return c.portal.call(svc(c).storage.load_site_icons)  # type: ignore[union-attr,no-any-return]


def in_force(c: TestClient) -> dict[str, Any]:
    out: dict[str, Any] = c.get("/api/v1/site/settings").json()["icons"]
    return out


def manifest_icons(c: TestClient) -> list[dict[str, str]]:
    r = c.get("/manifest.webmanifest", headers={"X-Test-User": ""})
    assert r.status_code == 200, r.text
    out: list[dict[str, str]] = r.json()["icons"]
    return out


def listed(u: dict[str, str]) -> list[dict[str, str]]:
    return [
        {"src": u["icon_192"], "sizes": "192x192", "type": "image/png"},
        {"src": u["icon_512"], "sizes": "512x512", "type": "image/png"},
        {"src": u["maskable_512"], "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ]


@pytest.fixture
def c(settings: Settings, tmp_path: Path) -> Iterator[TestClient]:
    # A built page, so the catch-all that answers index.html is in place.
    (tmp_path / "index.html").write_text("<!doctype html><title>sensable</title>")
    with stack(settings.model_copy(update={"static_dir": tmp_path})) as client:
        yield client


# ---------------------------------------------------------------- setting and resetting
def test_a_put_stores_audits_once_publishes_once_and_answers_the_urls(c: TestClient) -> None:
    raw = icons()
    sent = published(c)
    r = put(c, body(raw))
    assert r.status_code == 200, r.text
    assert r.json() == {"source": "uploaded", "urls": urls(raw)}
    assert stored(c) == raw
    sha = {name: hashlib.sha256(data).hexdigest() for name, data in raw.items()}
    assert audits(c) == [(ADMIN, "site_settings.icons", "icons", {"sha256": sha})]
    assert sent.count("site") == 1


def test_a_put_of_the_set_in_force_writes_and_publishes_nothing(c: TestClient) -> None:
    assert put(c, body(icons())).status_code == 200
    sent = published(c)
    r = put(c, body(icons()))
    assert r.status_code == 200 and r.json()["source"] == "uploaded"
    assert len(audits(c)) == 1 and sent == []


def test_a_second_put_replaces_the_set(c: TestClient) -> None:
    assert put(c, body(icons())).status_code == 200
    new = icons((10, 120, 40))
    assert put(c, body(new)).json() == {"source": "uploaded", "urls": urls(new)}
    assert stored(c) == new and len(audits(c)) == 2


def test_a_delete_returns_to_the_built_in_set_and_a_second_does_nothing(c: TestClient) -> None:
    assert put(c, body(icons())).status_code == 200
    sent = published(c)
    r = delete(c)
    assert r.status_code == 200, r.text
    assert r.json() == {"source": "built-in", "urls": BUILT_IN}
    assert stored(c) == {}
    assert audits(c)[1:] == [(ADMIN, "site_settings.icons", "icons", {"reset": True})]
    assert sent.count("site") == 1
    r = delete(c)
    assert r.status_code == 200 and r.json() == {"source": "built-in", "urls": BUILT_IN}
    assert len(audits(c)) == 2 and sent.count("site") == 1


# ---------------------------------------------------------------- where they appear
def test_the_manifest_site_and_settings_name_the_urls_in_force(c: TestClient) -> None:
    assert manifest_icons(c) == listed(BUILT_IN)
    assert c.get("/api/v1/site").json()["apple_touch_icon"] == BUILT_IN["apple_180"]
    assert in_force(c) == {"source": "built-in", "urls": BUILT_IN}
    raw = icons()
    assert put(c, body(raw)).status_code == 200
    assert manifest_icons(c) == listed(urls(raw))
    assert c.get("/api/v1/site").json()["apple_touch_icon"] == urls(raw)["apple_180"]
    assert in_force(c) == {"source": "uploaded", "urls": urls(raw)}
    patched = c.patch("/api/v1/site/settings", json={}, headers=H).json()
    assert patched["icons"] == {"source": "uploaded", "urls": urls(raw)}
    assert delete(c).status_code == 200
    assert manifest_icons(c) == listed(BUILT_IN)
    assert c.get("/api/v1/site").json()["apple_touch_icon"] == BUILT_IN["apple_180"]
    assert in_force(c) == {"source": "built-in", "urls": BUILT_IN}


def test_a_set_stored_before_a_restart_is_served_after_it(settings: Settings) -> None:
    raw = icons()
    with stack(settings) as c:
        assert put(c, body(raw)).status_code == 200
    with stack(settings) as c:
        assert manifest_icons(c) == listed(urls(raw))
        r = c.get(urls(raw)["icon_512"], headers={"X-Test-User": ""})
        assert r.status_code == 200 and r.content == raw["icon_512"]


# ---------------------------------------------------------------- serving
def test_a_stored_icon_is_served_without_a_session(c: TestClient) -> None:
    raw = icons()
    assert put(c, body(raw)).status_code == 200
    for name, data in raw.items():
        r = c.get(url(name, data), headers={"X-Test-User": ""})
        assert r.status_code == 200, (name, r.text)
        assert r.content == data
        assert r.headers["content-type"] == "image/png"
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "path",
    [
        "/icons/site/",
        "/icons/site",
        "/icons/site/icon_192-0000000000000000.png",
        "/icons/site/favicon-0000000000000000.png",
        "/icons/site/a/b.png",
    ],
)
def test_any_other_path_under_icons_site_is_404(c: TestClient, path: str) -> None:
    assert put(c, body(icons())).status_code == 200
    r = c.get(path, headers={"X-Test-User": ""})
    assert r.status_code == 404
    assert "<title>" not in r.text


def test_an_icon_is_404_after_delete(c: TestClient) -> None:
    raw = icons()
    assert put(c, body(raw)).status_code == 200
    assert delete(c).status_code == 200
    for name, data in raw.items():
        assert c.get(url(name, data), headers={"X-Test-User": ""}).status_code == 404


def test_a_nested_path_under_another_set_is_404(c: TestClient) -> None:
    raw = icons()
    assert put(c, body(raw)).status_code == 200
    r = c.get(url("icon_192", raw["icon_192"]) + "/x", headers={"X-Test-User": ""})
    assert r.status_code == 404


# ---------------------------------------------------------------- refusals
def _nothing_written(c: TestClient) -> None:
    assert stored(c) == {}
    assert audits(c) == []
    assert in_force(c) == {"source": "built-in", "urls": BUILT_IN}


@pytest.mark.parametrize("user", ["viewer@example.com", "op@example.com"])
def test_only_an_admin_may_put_or_delete(c: TestClient, user: str) -> None:
    assert put(c, body(icons()), user).status_code == 403
    _nothing_written(c)
    assert put(c, body(icons())).status_code == 200
    assert delete(c, user).status_code == 403
    assert stored(c) == icons() and len(audits(c)) == 1


def test_put_and_delete_need_the_csrf_header(c: TestClient) -> None:
    assert c.put(URL, json=body(icons())).status_code == 403
    _nothing_written(c)
    assert put(c, body(icons())).status_code == 200
    assert c.delete(URL).status_code == 403
    assert stored(c) == icons()


def _without(d: dict[str, str], key: str) -> dict[str, str]:
    return {k: v for k, v in d.items() if k != key}


@pytest.mark.parametrize(
    "payload",
    [
        _without(body(icons()), "apple_180"),
        {**body(icons()), "favicon": body(icons())["icon_192"]},
        {**body(icons()), "icon_192": "not base64!"},
        {**body(icons()), "icon_192": body(icons())["icon_192"][:-2]},
        {**body(icons()), "icon_192": 1},
        {**body(icons()), "icon_192": None},
        [],
    ],
    ids=["missing", "unknown", "not-base64", "bad-padding", "number", "null", "not-object"],
)
def test_a_body_out_of_shape_is_422_and_writes_nothing(c: TestClient, payload: Any) -> None:
    assert put(c, payload).status_code == 422
    _nothing_written(c)


def test_a_string_over_the_schemas_cap_is_422(c: TestClient) -> None:
    long = "A" * 699_056  # 524,292 bytes once decoded: past the cap before decoding
    r = put(c, {**body(icons()), "icon_512": long})
    assert r.status_code == 422
    # Refused by the request schema, before any decoding.
    assert [e["loc"] for e in r.json()["errors"]] == [["body", "icon_512"]]
    _nothing_written(c)


def test_decoded_bytes_over_512_kib_are_422(c: TestClient) -> None:
    head = png(512, 512)
    data = head + b"\x00" * (CAP + 1 - len(head))  # 699,052 characters: within the schema's cap
    encoded = base64.b64encode(data).decode()
    assert len(encoded) == 699_052
    r = put(c, {**body(icons()), "icon_512": encoded})
    assert r.status_code == 422 and "icon_512" in r.text
    _nothing_written(c)


def test_exactly_512_kib_is_accepted(c: TestClient) -> None:
    head = png(512, 512)
    data = head + b"\x00" * (CAP - len(head))
    assert put(c, {**body(icons()), "icon_512": base64.b64encode(data).decode()}).status_code == 200


@pytest.mark.parametrize(
    "data",
    [
        b"GIF89a" + b"\x00" * 100,
        png(192, 192)[8:],  # no signature
        png(192, 192)[:8] + png(192, 192)[33:],  # signature, then no IHDR
        png(192, 191),
        png(191, 192),
        png(512, 512),
        b"\x89PNG\r\n\x1a\n",
        # The right size in the right place, with a wrong signature or a wrong first chunk.
        b"\x89PNX\r\n\x1a\n" + png(192, 192)[8:],
        png(192, 192)[:12] + b"IDAT" + png(192, 192)[16:],
        # A signature and a chunk named IHDR, cut off before the width and height.
        png(192, 192)[:18],
    ],
    ids=[
        "gif",
        "no-signature",
        "no-ihdr",
        "short",
        "narrow",
        "another-size",
        "signature-only",
        "wrong-signature",
        "wrong-first-chunk",
        "truncated-ihdr",
    ],
)
def test_an_icon_that_is_not_a_png_of_its_size_is_422_naming_it(c: TestClient, data: bytes) -> None:
    r = put(c, {**body(icons()), "icon_192": base64.b64encode(data).decode()})
    assert r.status_code == 422
    assert "icon_192" in r.text
    _nothing_written(c)


def test_a_failed_write_leaves_the_set_in_force(
    c: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(svc(c).storage, "save_site_icons", broken)
    with pytest.raises(RuntimeError):
        put(c, body(icons()))
    assert in_force(c) == {"source": "built-in", "urls": BUILT_IN}
    assert manifest_icons(c) == listed(BUILT_IN)
