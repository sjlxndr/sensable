# SPDX-License-Identifier: Apache-2.0
"""The renderer of Pomerium's config from setup's base and Sensable's list of users
(docs/specs/users-in-zbui.md, Behaviors 11 to 13)."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from sensable import pomerium

ADMIN = "admin@example.com"
FILE_VIEWER = "family@example.com"
BASE: dict[str, Any] = {
    "verifier": "pomerium",
    "domain": "sensable.test",
    "auth_domain": "auth.sensable.test",
    "idp_provider": "oidc",
    "idp_client_id": "client",
    "idp_url": "https://idp.test",
    "cookie_expire": "12h",
    "tls": "local",
    "acme_email": None,
    "routes": [{"host": "z2m.sensable.test", "to": "http://zigbee2mqtt:8080", "websockets": True}],
    "users": [
        {"email": ADMIN, "role": "admin"},
        {"email": FILE_VIEWER, "role": "viewer"},
    ],
}


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path, Path]:
    base, users, out = tmp_path / "base", tmp_path / "users", tmp_path / "pomerium"
    for d in (base, users, out):
        d.mkdir()
    (base / "base.json").write_text(json.dumps(BASE))
    return base, users, out


def listed(users_dir: Path, body: Any) -> None:
    text = body if isinstance(body, str) else json.dumps(body)
    (users_dir / "users.json").write_text(text)


def conf(out: Path) -> dict[str, Any]:
    return yaml.safe_load((out / "config.yaml").read_text())  # type: ignore[no-any-return]


def allowed(c: dict[str, Any]) -> list[str]:
    main = c["routes"][-2] if c["routes"][-1]["from"].startswith("https://z2m") else c["routes"][-1]
    return [x["email"]["is"] for x in main["policy"][0]["allow"]["or"]]


def admins(c: dict[str, Any]) -> list[str]:
    z2m = next(r for r in c["routes"] if r["from"] == "https://z2m.sensable.test")
    return [x["email"]["is"] for x in z2m["policy"][0]["allow"]["or"]]


def test_without_a_list_it_renders_the_files_users(dirs: tuple[Path, Path, Path]) -> None:
    base, users, out = dirs
    assert pomerium.render_once(base, users, out) is True
    c = conf(out)
    assert allowed(c) == [ADMIN, FILE_VIEWER]
    assert admins(c) == [ADMIN]
    assert (out / "config.yaml").read_text() == pomerium.config_text(BASE, None)
    assert (out / "config.yaml").read_text().startswith(pomerium.HEADER)


def test_with_a_list_the_files_admins_and_the_listed_users(dirs: tuple[Path, Path, Path]) -> None:
    base, users, out = dirs
    listed(users, {"users": [{"email": "new@example.com", "role": "operator"}]})
    assert pomerium.render_once(base, users, out) is True
    c = conf(out)
    assert allowed(c) == [ADMIN, "new@example.com"]  # the file's viewer is the database's now
    assert admins(c) == [ADMIN]
    # every protected route carries the same allow policy
    protected = [r for r in c["routes"] if "policy" in r and r["from"] == "https://sensable.test"]
    assert len(protected) == 2 and all(r["policy"] == protected[0]["policy"] for r in protected)


def test_app_routes_target_the_ingress() -> None:
    # Blue/green: Pomerium targets the controlled ingress, never an app service directly
    # (docs/specs/blue-green-standup.md, in-scope item 5).
    c = yaml.safe_load(pomerium.config_text(BASE, None))
    app_routes = [r for r in c["routes"] if r["from"] == "https://sensable.test"]
    assert app_routes
    assert all(r["to"] == "http://ingress:8000" for r in app_routes)
    assert not any(r.get("to") == "http://app:8000" for r in c["routes"])


@pytest.mark.parametrize(
    "body",
    [
        "{not json",
        "[]",
        '{"users": {}}',
        '{"users": [["new@example.com", "viewer"]]}',
        '{"users": [{"email": "new@example.com"}]}',
        '{"nobody": []}',
    ],
)
def test_a_list_that_is_not_a_list_of_users_changes_nothing(
    dirs: tuple[Path, Path, Path], body: str, caplog: pytest.LogCaptureFixture
) -> None:
    base, users, out = dirs
    (out / "config.yaml").write_text("kept\n")
    listed(users, body)
    with caplog.at_level(logging.ERROR, logger="sensable.pomerium"):
        assert pomerium.render_once(base, users, out) is False
    assert (out / "config.yaml").read_text() == "kept\n"
    assert caplog.messages


def test_over_the_limit_changes_nothing(
    dirs: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert pomerium.MAX_USERS == 1000
    monkeypatch.setattr(pomerium, "MAX_USERS", 2)
    base, users, out = dirs
    (out / "config.yaml").write_text("kept\n")
    three = [{"email": f"u{i}@example.com", "role": "viewer"} for i in range(3)]
    listed(users, {"users": three})
    assert pomerium.render_once(base, users, out) is False
    assert (out / "config.yaml").read_text() == "kept\n"
    listed(users, {"users": three[:2]})
    assert pomerium.render_once(base, users, out) is True


@pytest.mark.parametrize(
    "entry",
    [
        {"email": "not-an-address", "role": "viewer"},
        {"email": "Name <x@example.com>", "role": "viewer"},
        {"email": "x\x07@example.com", "role": "viewer"},
        {"email": "boss@example.com", "role": "admin"},
        {"email": "x@example.com", "role": "owner"},
        {"email": 5, "role": "viewer"},
    ],
)
def test_a_bad_entry_is_left_out(
    dirs: tuple[Path, Path, Path], entry: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    base, users, out = dirs
    good = {"email": "new@example.com", "role": "viewer"}
    listed(users, {"users": [entry, good]})
    with caplog.at_level(logging.WARNING, logger="sensable.pomerium"):
        assert pomerium.render_once(base, users, out) is True
    c = conf(out)
    assert allowed(c) == [ADMIN, "new@example.com"]
    assert admins(c) == [ADMIN]
    assert any("left out" in m for m in caplog.messages), caplog.messages


def test_an_unchanged_result_writes_nothing(dirs: tuple[Path, Path, Path]) -> None:
    base, users, out = dirs
    pomerium.render_once(base, users, out)
    before = os.stat(out / "config.yaml")
    assert pomerium.render_once(base, users, out) is False
    after = os.stat(out / "config.yaml")
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)


def test_an_overwritten_config_is_rendered_again(dirs: tuple[Path, Path, Path]) -> None:
    base, users, out = dirs
    listed(users, {"users": [{"email": "new@example.com", "role": "viewer"}]})
    pomerium.render_once(base, users, out)
    (out / "config.yaml").write_text(pomerium.config_text(BASE, None))  # as setup wrote it before
    assert pomerium.render_once(base, users, out) is True
    assert "new@example.com" in allowed(conf(out))


def test_a_missing_or_unreadable_base_writes_nothing(dirs: tuple[Path, Path, Path]) -> None:
    base, users, out = dirs
    (base / "base.json").unlink()
    assert pomerium.render_once(base, users, out) is False
    assert not (out / "config.yaml").exists()
    (base / "base.json").write_text("{broken")
    assert pomerium.render_once(base, users, out) is False
    assert not (out / "config.yaml").exists()


@pytest.mark.parametrize(
    "written",
    [
        # As setup writes them (docs/specs/jwt-header-pomerium.md; lan-only-stack.md, item 5).
        {"verifier": "jwt-header", "domain": "sensable.test", "tls": "local", "acme_email": ""},
        # As setup writes it for lan-only (docs/specs/lan-only-stack.md, design item 5).
        {"verifier": "lan-only", "domain": "sensable.test", "tls": "local", "routes": []},
    ],
)
def test_another_verifier_exits(dirs: tuple[Path, Path, Path], written: dict[str, Any]) -> None:
    base, users, out = dirs
    (base / "base.json").write_text(json.dumps(written))
    assert pomerium.run(base, users, out, interval=0, polls=3) == 0
    assert list(out.iterdir()) == []


APP = "https://sensable.test"
INGRESS = "http://ingress:8000"
LOCAL = {
    "address": ":443",
    "http_redirect_addr": ":80",
    "certificates": [{"cert": "/certs/server.crt", "key": "/certs/server.key"}],
}
ACME = {
    "address": ":443",
    "http_redirect_addr": ":80",
    "autocert": True,
    "autocert_dir": "/data/autocert",
    "autocert_email": "ops@sensable.test",
}
PLAIN = {"address": ":80", "insecure_server": True}


@pytest.mark.parametrize(
    "tls,listen", [("local", LOCAL), ("acme", ACME), ("tunnel", PLAIN), ("proxy", PLAIN)]
)
def test_jwt_header_passes_every_route_but_metrics(tls: str, listen: dict[str, Any]) -> None:
    """docs/specs/jwt-header-pomerium.md, criteria 2 and 3: the text is the property here; the
    image test in tests/ci serves it."""
    base = {"verifier": "jwt-header", "domain": "sensable.test", "tls": tls}
    conf = yaml.safe_load(pomerium.config_text({**base, "acme_email": "ops@sensable.test"}, None))
    public = {"to": INGRESS, "allow_public_unauthenticated_access": True}
    assert conf.pop("routes") == [
        {
            "from": APP,
            "prefix": "/metrics",
            "to": INGRESS,
            "policy": [{"deny": {"or": [{"accept": True}]}}],
        },
        {"from": APP, "path": "/api/v1/events", "timeout": "0s", "idle_timeout": "0s", **public},
        {"from": APP, **public},
    ]
    assert conf == {"log_level": "info", **listen}


def test_the_loop_renders_each_change(dirs: tuple[Path, Path, Path]) -> None:
    base, users, out = dirs
    assert pomerium.run(base, users, out, interval=0, polls=1) == 0
    assert allowed(conf(out)) == [ADMIN, FILE_VIEWER]
    listed(users, {"users": []})
    assert pomerium.run(base, users, out, interval=0, polls=1) == 0
    assert allowed(conf(out)) == [ADMIN]


def test_temporary_names_differ_and_nothing_else_is_left(
    dirs: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    base, users, out = dirs
    (out / "autocert").mkdir()
    names: list[str] = []
    real = os.replace

    def spy(src: Any, dst: Any) -> None:
        names.append(Path(src).name)
        real(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    pomerium.write_atomic(out / "config.yaml", "one\n")
    pomerium.write_atomic(out / "config.yaml", "two\n")
    assert len(names) == 2 and names[0] != names[1]
    pomerium.render_once(base, users, out)
    assert sorted(p.name for p in out.iterdir()) == ["autocert", "config.yaml"]


def test_the_health_check_says_whether_the_config_is_current(dirs: tuple[Path, Path, Path]) -> None:
    base, users, out = dirs
    assert pomerium.current(base, users, out) is False  # nothing rendered yet
    pomerium.render_once(base, users, out)
    assert pomerium.current(base, users, out) is True
    listed(users, {"users": [{"email": "new@example.com", "role": "viewer"}]})
    assert pomerium.current(base, users, out) is False  # not rendered since the list changed
    pomerium.render_once(base, users, out)
    assert pomerium.current(base, users, out) is True
    listed(users, "{not json")
    assert pomerium.current(base, users, out) is False  # a refused list
    listed(users, {"users": []})
    pomerium.render_once(base, users, out)
    (base / "base.json").write_text("{broken")
    assert pomerium.current(base, users, out) is False  # an unreadable base


def test_sigterm_stops_the_command_with_0(dirs: tuple[Path, Path, Path]) -> None:
    """As a container's PID 1, an unhandled SIGTERM would be ignored until Docker kills it."""
    base, users, out = dirs
    args = ["render-pomerium", "--base", str(base), "--users", str(users), "--out", str(out)]
    proc = subprocess.Popen(  # noqa: S603 - this interpreter, fixed arguments
        [sys.executable, "-m", "sensable", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    for _ in range(100):
        if (out / "config.yaml").exists():
            break
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=5) == 0, proc.stderr.read() if proc.stderr else ""
    assert sorted(p.name for p in out.iterdir()) == ["config.yaml"]
