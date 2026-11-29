# SPDX-License-Identifier: Apache-2.0
import base64
import hashlib
import shutil
from pathlib import Path

import yaml

from zbui.setup import mosquitto_hash, parse_env, run

from .conftest import REPO


def _repo(tmp_path: Path, env: str) -> Path:
    (tmp_path / "config").mkdir()
    shutil.copy(REPO / "config" / "zbui.example.yaml", tmp_path / "config" / "zbui.yaml")
    (tmp_path / "deploy" / "mosquitto").mkdir(parents=True)
    shutil.copy(REPO / "deploy/mosquitto/mosquitto.conf", tmp_path / "deploy/mosquitto")
    (tmp_path / ".env").write_text(env)
    return tmp_path


def _inputs_sha256(root: Path, rels: list[str]) -> str:
    h = hashlib.sha256()
    for rel in rels:
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    return h.hexdigest()


APP_INPUTS = ["config/zbui.yaml"]
MOSQUITTO_INPUTS = [
    "data/mosquitto/config/passwd",
    "data/mosquitto/config/acl",
    "deploy/mosquitto/mosquitto.conf",
]


ENV = """COMPOSE_PROFILES=dev
ZBUI_DOMAIN=zbui.localhost
ZBUI_TLS=local
ZBUI_IDP_PROVIDER=google
ZBUI_IDP_CLIENT_ID=abc
ZBUI_IDP_CLIENT_SECRET="s3cret # not a comment"
ZBUI_ZIGBEE_CHANNEL=20
"""


def test_mosquitto_hash_format() -> None:
    h = mosquitto_hash("pw")
    _, seven, it, salt, dk = h.split("$")
    assert seven == "7" and it == "101"
    expect = hashlib.pbkdf2_hmac("sha512", b"pw", base64.b64decode(salt), 101, 64)
    assert base64.b64decode(dk) == expect


def test_parse_env_quotes_and_comments(tmp_path: Path) -> None:
    f = tmp_path / ".env"
    f.write_text('A=1 # c\nB="x # y"\n# skip\nC=\n')
    assert parse_env(f) == {"A": "1", "B": "x # y", "C": ""}


def test_setup_is_idempotent(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    snap = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert run(root) == 0
    again = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert snap == again, "second run must not change anything"
    acl = (root / "data/mosquitto/config/acl").read_text()
    assert "user simulator" in acl
    z2m = yaml.safe_load((root / "data/z2m/configuration.yaml").read_text())
    assert z2m["advanced"]["channel"] == 20 and z2m["serial"]["adapter"] == "ember"
    assert z2m["mqtt"]["password"] == "!secret mqtt_password"
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert pom["authenticate_service_url"] == "https://auth.zbui.localhost"
    main = pom["routes"][-1]
    assert main["policy"][0]["allow"]["or"] == [{"email": {"is": "you@example.com"}}]
    assert "IDP_CLIENT_SECRET=s3cret # not a comment" in (root / "secrets/pomerium.env").read_text()
    assert (root / "secrets").stat().st_mode & 0o077 == 0


def test_env_files_carry_a_hash_of_start_time_inputs(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    mosq_file = root / "data/mosquitto.env"
    assert mosq_file.stat().st_mode & 0o777 == 0o600
    app = parse_env(root / "data/app.env")["ZBUI_INPUTS_SHA256"]
    mosq = parse_env(mosq_file)["ZBUI_INPUTS_SHA256"]
    assert app == _inputs_sha256(root, APP_INPUTS)
    assert mosq == _inputs_sha256(root, MOSQUITTO_INPUTS)

    cfg = root / "config/zbui.yaml"
    cfg.write_text(cfg.read_text().replace("name: My Garden", "name: Other Garden"))
    assert run(root) == 0
    app2 = parse_env(root / "data/app.env")["ZBUI_INPUTS_SHA256"]
    assert app2 != app and app2 == _inputs_sha256(root, APP_INPUTS)
    assert parse_env(mosq_file)["ZBUI_INPUTS_SHA256"] == mosq

    (root / ".env").write_text(ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=zigbee"))
    assert run(root) == 0
    mosq2 = parse_env(mosq_file)["ZBUI_INPUTS_SHA256"]
    assert mosq2 != mosq and mosq2 == _inputs_sha256(root, MOSQUITTO_INPUTS)

    conf = root / "deploy/mosquitto/mosquitto.conf"
    conf.write_text(conf.read_text() + "# changed\n")
    assert run(root) == 0
    mosq3 = parse_env(mosq_file)["ZBUI_INPUTS_SHA256"]
    assert mosq3 != mosq2 and mosq3 == _inputs_sha256(root, MOSQUITTO_INPUTS)


def _acl_users(acl: str) -> dict[str, list[str]]:
    users: dict[str, list[str]] = {}
    current: list[str] = []
    for line in acl.splitlines():
        if line.startswith("user "):
            current = users.setdefault(line.split(" ", 1)[1], [])
        elif line.startswith("topic "):
            current.append(line)
    return users


def test_app_acl_allows_only_commands_and_three_bridge_requests(tmp_path: Path) -> None:
    """ADR-0015 and ADR-0016: the app may write device `/set` topics and three bridge requests.

    Asserts the generated ACL text; what Mosquitto then allows needs a running broker.
    """
    root = _repo(tmp_path, ENV)
    run(root)
    zbui = _acl_users((root / "data/mosquitto/config/acl").read_text())["zbui"]
    assert zbui == [
        "topic read zigbee2mqtt/#",
        "topic write zigbee2mqtt/+/set",
        "topic write zigbee2mqtt/+/+/set",
        "topic write zigbee2mqtt/+/+/+/set",
        "topic write zigbee2mqtt/bridge/request/permit_join",
        "topic write zigbee2mqtt/bridge/request/device/remove",
        "topic write zigbee2mqtt/bridge/request/device/rename",
    ]


def test_disabling_simulator_removes_its_account(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    run(root)
    (root / ".env").write_text(ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=zigbee"))
    run(root)
    assert "simulator" not in (root / "data/mosquitto/config/passwd").read_text()
    assert "user simulator" not in (root / "data/mosquitto/config/acl").read_text()


def test_channel_change_after_network_formed_is_refused(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, ENV)
    run(root)
    (root / ".env").write_text(ENV.replace("CHANNEL=20", "CHANNEL=15"))
    run(root)
    assert (
        yaml.safe_load((root / "data/z2m/configuration.yaml").read_text())["advanced"]["channel"]
        == 20
    )
    assert "re-pairing" in capsys.readouterr().out


def test_invalid_env_fails_fast(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, "ZBUI_TLS=acme\nZBUI_DOMAIN=zbui.localhost\nZBUI_ZIGBEE_CHANNEL=40\n")
    assert run(root) == 2
    err = capsys.readouterr().err
    assert "ZBUI_IDP_CLIENT_ID is required" in err
    assert "11-26" in err and "real public domain" in err


PROXY_ENV = """COMPOSE_PROFILES=zigbee
COMPOSE_FILE=compose.yaml:compose.proxy.yaml
ZBUI_DOMAIN=zbui.example.org
ZBUI_TLS=proxy
ZBUI_HTTPS_PORT=18443
ZBUI_IDP_PROVIDER=google
ZBUI_IDP_CLIENT_ID=abc
ZBUI_IDP_CLIENT_SECRET=s3cret
"""


def _app_env(root: Path) -> dict[str, str]:
    return parse_env(root / "data/app.env")


def test_proxy_mode_serves_plain_http_on_the_public_https_url(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, PROXY_ENV)
    assert run(root) == 0
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert pom["address"] == ":80" and pom["insecure_server"] is True
    assert not {"autocert", "certificates", "http_redirect_addr"} & pom.keys()
    assert pom["authenticate_service_url"] == "https://auth.zbui.example.org"
    app = _app_env(root)
    assert app["ZBUI_PUBLIC_URL"] == "https://zbui.example.org"
    assert app["ZBUI_AUTH_JWKS_URL"] == "http://zbui.example.org/.well-known/pomerium/jwks.json"
    assert "ZBUI_AUTH_JWKS_CA_FILE" not in app
    assert "setup ok: https://zbui.example.org (tls=proxy," in capsys.readouterr().out
    assert not (root / "data/certs/ca.crt").exists()


def test_proxy_mode_without_the_overlay_is_refused(tmp_path: Path, capsys, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # Only .env counts: ./zbui passes Compose the COMPOSE_FILE from .env, never the shell's.
    monkeypatch.setenv("COMPOSE_FILE", "compose.yaml:compose.proxy.yaml")
    cases = ("", "COMPOSE_FILE=compose.yaml\n", "COMPOSE_FILE=compose.yaml:other.yaml\n")
    for n, files in enumerate(cases):
        env = PROXY_ENV.replace("COMPOSE_FILE=compose.yaml:compose.proxy.yaml\n", files)
        (tmp_path / str(n)).mkdir()
        root = _repo(tmp_path / str(n), env)
        assert run(root) == 2
        assert "compose.proxy.yaml" in capsys.readouterr().err
        assert not (root / "data/pomerium/config.yaml").exists()
