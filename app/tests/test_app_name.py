# SPDX-License-Identifier: Apache-2.0
"""The app's own name, set in config/sensable.yaml and stored at start (docs/specs/app-name.md)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig, load_site_config
from sensable.storage.tables import audit_log

from .conftest import HeaderVerifier, site_config
from .transports import TRANSPORTS


@contextmanager
def stack(settings: Settings, cfg: SiteConfig) -> Iterator[TestClient]:
    app = create_app(
        settings, cfg, verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


def named(name: str | None) -> SiteConfig:
    return site_config() if name is None else site_config(app_name=name)


def in_force(c: TestClient) -> str:
    return c.get("/api/v1/site").json()["app_name"]  # type: ignore[no-any-return]


def audits(c: TestClient) -> list[tuple[str, str, str | None, Any]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]

    async def rows() -> list[tuple[str, str, str | None, Any]]:
        async with svc.storage.engine.connect() as conn:
            res = await conn.execute(
                select(audit_log)
                .where(audit_log.c.action == "app_name.set")
                .order_by(audit_log.c.id)
            )
            return [(r.actor, r.action, r.target, r.detail) for r in res]

    return c.portal.call(rows)  # type: ignore[no-any-return]


def test_the_files_name_is_stored_and_audited_once(settings: Settings) -> None:
    with stack(settings, named("Garden Sense")) as c:
        assert in_force(c) == "Garden Sense"
    with stack(settings, named("Garden Sense")) as c:
        assert in_force(c) == "Garden Sense"
        assert audits(c) == [
            ("config/sensable.yaml", "app_name.set", None, {"value": "Garden Sense"})
        ]


def test_with_no_key_the_stored_name_stays_and_a_new_one_replaces_it(settings: Settings) -> None:
    with stack(settings, named("Garden Sense")):
        pass
    with stack(settings, named(None)) as c:
        assert in_force(c) == "Garden Sense"
    with stack(settings, named("Greenhouse Watch")) as c:
        assert in_force(c) == "Greenhouse Watch"
        assert [a[3] for a in audits(c)] == [
            {"value": "Garden Sense"},
            {"value": "Greenhouse Watch"},
        ]


def test_with_no_key_and_nothing_stored_the_name_is_sensable(settings: Settings) -> None:
    with stack(settings, named(None)) as c:
        assert in_force(c) == "Sensable"
        assert audits(c) == []


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        ("x" * 61, "at most 60 characters"),
        ("   ", "must not be empty"),
        ("Garden\nSense", "control characters"),
    ],
)
def test_a_name_clean_text_refuses_fails_validation(bad: str, why: str) -> None:
    with pytest.raises(ValidationError, match=why):
        named(bad)


def test_the_name_is_trimmed() -> None:
    assert named("  Garden Sense ").app_name == "Garden Sense"


def test_a_name_over_60_characters_in_the_file_fails_loading(tmp_path: Path) -> None:
    f = tmp_path / "sensable.yaml"
    f.write_text("app_name: " + "x" * 61 + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="at most 60 characters"):
        load_site_config(f)


@pytest.mark.parametrize(
    "body",
    [{"site": {"timezone": "UTC"}}, {"units": {"temperature": "celsius"}}],
)
def test_the_site_refusals_before_the_switch_do_not_name_the_software(
    settings: Settings, body: dict[str, Any]
) -> None:
    # Behavior 5: the refusal keeps the file's name and drops the software's.
    with stack(settings, named("Garden Sense")) as c:
        r = c.patch(
            "/api/v1/site/settings",
            json=body,
            headers={"X-Requested-With": "sensable", "Origin": "https://sensable.test"},
        )
        assert r.status_code == 409, r.text
        assert "config/sensable.yaml" in r.json()["detail"]
        assert re.search(r"(?<![/.\w])Sensable(?![.\w])", r.json()["detail"]) is None
