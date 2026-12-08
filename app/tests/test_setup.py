# SPDX-License-Identifier: Apache-2.0
import base64
import hashlib
import ipaddress
import json
import os
import shutil
from pathlib import Path

import pytest
import yaml

from zbui import pomerium
from zbui.auth import JwtHeaderVerifier, LanOnlyVerifier, build_verifier
from zbui.config import Settings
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


@pytest.mark.example_config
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


def _database_url(root: Path) -> str:
    return parse_env(root / "data/app.env")["ZBUI_DATABASE_URL"]


def test_timescale_names_default_to_sensable(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=dev,timescale"))
    assert run(root) == 0
    pw = (root / "secrets/postgres_password.txt").read_text().strip()
    assert _database_url(root) == f"postgresql+asyncpg://sensable:{pw}@timescale:5432/sensable"


def test_timescale_names_come_from_the_settings(tmp_path: Path) -> None:
    env = ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=dev,timescale")
    root = _repo(tmp_path, env + "SENSABLE_POSTGRES_USER=olduser\nSENSABLE_POSTGRES_DB=olddb\n")
    assert run(root) == 0
    pw = (root / "secrets/postgres_password.txt").read_text().strip()
    assert _database_url(root) == f"postgresql+asyncpg://olduser:{pw}@timescale:5432/olddb"


@pytest.mark.example_config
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


@pytest.mark.example_config
def test_app_acl_allows_only_commands_and_five_bridge_requests(tmp_path: Path) -> None:
    """ADR-0015, ADR-0016 and ADR-0022: the app may write device `/set` topics and five bridge
    requests.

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
        "topic write zigbee2mqtt/bridge/request/device/interview",
        "topic write zigbee2mqtt/bridge/request/device/configure",
    ]


@pytest.mark.example_config
def test_disabling_simulator_removes_its_account(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    run(root)
    (root / ".env").write_text(ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=zigbee"))
    run(root)
    assert "simulator" not in (root / "data/mosquitto/config/passwd").read_text()
    assert "user simulator" not in (root / "data/mosquitto/config/acl").read_text()


@pytest.mark.example_config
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


@pytest.mark.example_config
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


@pytest.mark.example_config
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


@pytest.mark.parametrize(
    ("tls", "domain", "extra"),
    [
        ("local", "zbui.localhost", ""),
        ("acme", "zbui.example.org", ""),
        ("tunnel", "zbui.example.org", "ZBUI_CLOUDFLARE_TUNNEL_TOKEN=t0ken\n"),
    ],
)
@pytest.mark.example_config
def test_the_public_url_has_no_port_whatever_the_host_port(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, tls: str, domain: str, extra: str
) -> None:
    env = (
        f"ZBUI_DOMAIN={domain}\nZBUI_TLS={tls}\nZBUI_HTTPS_PORT=8443\nZBUI_IDP_PROVIDER=google\n"
        f"ZBUI_IDP_CLIENT_ID=abc\nZBUI_IDP_CLIENT_SECRET=s3cret\n{extra}"
    )
    root = _repo(tmp_path, env)
    assert run(root) == 0
    app = _app_env(root)
    assert app["ZBUI_PUBLIC_URL"] == app["ZBUI_VAPID_SUBJECT"] == f"https://{domain}"
    assert f"setup ok: https://{domain} (tls={tls}," in capsys.readouterr().out


@pytest.mark.example_config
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


# ---------------------------------------------------------------- local CA (docs/specs/local-ca-names.md)
def _local_env(domain: str = "zbui.localhost", **extra: str) -> str:
    env = ENV.replace("ZBUI_DOMAIN=zbui.localhost", f"ZBUI_DOMAIN={domain}")
    return env + "".join(f"{k}={v}\n" for k, v in extra.items())


def _ca_files(root: Path) -> dict[str, bytes]:
    files = ["data/certs/ca.crt", "secrets/local-ca.key", "data/certs/server.crt"]
    return {f: (root / f).read_bytes() for f in files}


def _permitted(root: Path) -> list[str]:
    from cryptography import x509

    ca = x509.load_pem_x509_certificate((root / "data/certs/ca.crt").read_bytes())
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints).value
    return sorted(n.value for n in nc.permitted_subtrees or [])


def _verify_every_name(root: Path) -> list[str]:
    """Verifies the leaf against the local CA, name constraints included, for each of its names."""
    import datetime as dt

    from cryptography import x509
    from cryptography.x509.verification import PolicyBuilder, Store

    ca = x509.load_pem_x509_certificate((root / "data/certs/ca.crt").read_bytes())
    leaf = x509.load_pem_x509_certificate((root / "data/certs/server.crt").read_bytes())
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    dns = names.get_values_for_type(x509.DNSName)
    policy = PolicyBuilder().store(Store([ca])).time(dt.datetime.now(dt.UTC))
    for name in dns:
        policy.build_server_verifier(x509.DNSName(name)).verify(leaf, [])
    return sorted(dns)


def _ca_notes(out: str) -> list[str]:
    return [line for line in out.splitlines() if "local CA" in line]


@pytest.mark.example_config
def test_domain_change_replaces_the_local_ca(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, _local_env())
    assert run(root) == 0
    before = _ca_files(root)
    capsys.readouterr()
    (root / ".env").write_text(_local_env("zbui.home.arpa"))
    assert run(root) == 0
    after = _ca_files(root)
    assert after["data/certs/ca.crt"] != before["data/certs/ca.crt"]
    assert after["secrets/local-ca.key"] != before["secrets/local-ca.key"]
    assert _permitted(root) == ["zbui.home.arpa"]
    assert _verify_every_name(root) == [
        "auth.zbui.home.arpa",
        "z2m.zbui.home.arpa",
        "zbui.home.arpa",
    ]
    (note,) = _ca_notes(capsys.readouterr().out)
    assert "replaced local CA" in note
    assert "auth.zbui.home.arpa, z2m.zbui.home.arpa, zbui.home.arpa" in note
    assert "trust the new data/certs/ca.crt" in note and "./zbui restart" in note


@pytest.mark.example_config
def test_upgrade_reissues_a_leaf_signed_by_a_ca_that_does_not_cover_it(tmp_path: Path) -> None:
    """The state #44 left behind: a leaf for the new names, signed by the old domain's CA."""
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    root = _repo(tmp_path, _local_env())
    assert run(root) == 0
    old_key = serialization.load_pem_private_key((root / "secrets/local-ca.key").read_bytes(), None)
    old_ca = x509.load_pem_x509_certificate((root / "data/certs/ca.crt").read_bytes())
    names = ["auth.zbui.home.arpa", "z2m.zbui.home.arpa", "zbui.home.arpa"]
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "zbui.home.arpa")]))
        .issuer_name(old_ca.subject)
        .public_key(leaf_key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=397))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(old_key.public_key()), False
        )
        .sign(old_key, hashes.SHA256())
    )
    (root / "data/certs/server.crt").write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    (root / ".env").write_text(_local_env("zbui.home.arpa"))
    assert run(root) == 0
    assert _permitted(root) == ["zbui.home.arpa"]
    assert _verify_every_name(root) == names


@pytest.mark.parametrize(
    ("extra", "outside"),
    [
        ({"ZBUI_AUTH_DOMAIN": "login.localhost"}, "login.localhost"),
        # A shared suffix without a label boundary is not under the domain.
        ({"ZBUI_LOCAL_CERT_EXTRA_NAMES": "myzbui.localhost"}, "myzbui.localhost"),
    ],
    ids=["auth", "suffix-not-a-label"],
)
@pytest.mark.example_config
def test_fresh_ca_covers_a_name_outside_the_domain(
    tmp_path: Path, extra: dict[str, str], outside: str
) -> None:
    root = _repo(tmp_path, _local_env(**extra))
    assert run(root) == 0
    assert _permitted(root) == sorted([outside, "zbui.localhost"])
    assert outside in _verify_every_name(root)


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"ZBUI_AUTH_DOMAIN": "Auth.ZBUI.localhost"},
        {"ZBUI_LOCAL_CERT_EXTRA_NAMES": "idp.zbui.localhost"},
    ],
    ids=["defaults", "auth-uppercase", "extra-under-domain"],
)
@pytest.mark.example_config
def test_ca_permits_only_the_domain_when_every_name_is_under_it(
    tmp_path: Path, extra: dict[str, str]
) -> None:
    root = _repo(tmp_path, _local_env(**extra))
    assert run(root) == 0
    assert _permitted(root) == ["zbui.localhost"]
    _verify_every_name(root)


@pytest.mark.example_config
def test_extra_name_under_the_domain_keeps_the_ca(tmp_path: Path) -> None:
    root = _repo(tmp_path, _local_env())
    assert run(root) == 0
    before = _ca_files(root)
    (root / ".env").write_text(_local_env(ZBUI_LOCAL_CERT_EXTRA_NAMES="idp.zbui.localhost"))
    assert run(root) == 0
    after = _ca_files(root)
    assert after["data/certs/ca.crt"] == before["data/certs/ca.crt"]
    assert after["data/certs/server.crt"] != before["data/certs/server.crt"]
    assert "idp.zbui.localhost" in _verify_every_name(root)


@pytest.mark.example_config
def test_removing_an_outside_name_keeps_the_ca(tmp_path: Path) -> None:
    root = _repo(tmp_path, _local_env(ZBUI_LOCAL_CERT_EXTRA_NAMES="zbui.home.arpa"))
    assert run(root) == 0
    assert _permitted(root) == ["zbui.home.arpa", "zbui.localhost"]
    ca = (root / "data/certs/ca.crt").read_bytes()
    (root / ".env").write_text(_local_env())
    assert run(root) == 0
    assert (root / "data/certs/ca.crt").read_bytes() == ca
    assert "zbui.home.arpa" not in _verify_every_name(root)


@pytest.mark.example_config
def test_rerun_with_an_outside_name_changes_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path, _local_env(ZBUI_AUTH_DOMAIN="login.localhost"))
    assert run(root) == 0
    before = _ca_files(root)
    assert run(root) == 0
    assert _ca_files(root) == before


@pytest.mark.example_config
def test_ca_without_key_identifier_is_replaced_with_one_note(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    root = _repo(tmp_path, _local_env())
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "old CA")])
    now = dt.datetime.now(dt.UTC)
    old = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    (root / "secrets").mkdir()
    (root / "secrets/local-ca.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    (root / "data/certs").mkdir(parents=True)
    (root / "data/certs/ca.crt").write_bytes(old.public_bytes(serialization.Encoding.PEM))
    assert run(root) == 0
    (note,) = _ca_notes(capsys.readouterr().out)
    assert "replaced outdated local CA" in note and "./zbui restart" in note
    assert _permitted(root) == ["zbui.localhost"]
    _verify_every_name(root)


# ---------------------------------------------------------------- app settings from .env (docs/specs/env-passthrough.md)
JWT_ENV = """ZBUI_DOMAIN=zbui.localhost
ZBUI_TLS=local
ZBUI_AUTH_VERIFIER=jwt-header
ZBUI_AUTH_JWKS_URL=https://team.example.com/cdn-cgi/access/certs
ZBUI_AUTH_AUDIENCE=aud-tag
"""
LAN_ENV = """ZBUI_DOMAIN=zbui.localhost
ZBUI_TLS=local
ZBUI_AUTH_VERIFIER=lan-only
"""
GENERAL = {
    "ZBUI_LOG_LEVEL": "debug",
    "ZBUI_METRICS_ENABLED": "true",
    "ZBUI_API_DOCS_ENABLED": "true",
    "ZBUI_COMMAND_RESEND_AFTER": "7.5",
    "ZBUI_COMMAND_MAX_SENDS": "5",
    "ZBUI_REMOTE_RESEND_AFTER": "30",
    "ZBUI_REMOTE_MAX_SENDS": "4",
    "ZBUI_REMOTE_LIMIT": "3600",
}


@pytest.fixture
def no_zbui_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for k in list(os.environ):
        if k.startswith("ZBUI_"):
            monkeypatch.delenv(k)
    return monkeypatch


def _set(env: str, **values: str) -> str:
    """``env`` with each ``values`` key replaced or appended (key ``X`` is written ``ZBUI_X``)."""
    lines = [
        ln for ln in env.splitlines() if ln.split("=", 1)[0] not in {f"ZBUI_{k}" for k in values}
    ]
    return "\n".join(lines + [f"ZBUI_{k}={v}" for k, v in values.items()]) + "\n"


def _load_settings(root: Path, mp: pytest.MonkeyPatch) -> Settings:
    """Settings as the app gets them: data/app.env's values in the process environment."""
    for k, v in parse_env(root / "data/app.env").items():
        mp.setenv(k, v)
    return Settings()


def _refused(tmp_path: Path, env: str, capsys, *names: str) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, env)
    assert run(root) == 2
    err = capsys.readouterr().err
    for name in names:
        assert name in err, err
    assert not (root / "data/app.env").exists()


@pytest.mark.example_config
def test_jwt_header_settings_reach_the_verifier(tmp_path: Path, no_zbui_env) -> None:  # type: ignore[no-untyped-def]
    no_zbui_env.setenv("ZBUI_MQTT_PORT", "not-a-number")  # not setup's to check
    env = _set(
        JWT_ENV,
        AUTH_AUDIENCE="'a$HOME #x ${FOO}'",
        AUTH_ISSUER="https://team.example.com",
        AUTH_JWT_HEADER="Cf-Access-Jwt-Assertion",
        AUTH_EMAIL_CLAIM="upn",
        AUTH_ALGORITHMS="RS256,ES256",
    )
    root = _repo(tmp_path, env)
    assert run(root) == 0
    app = _app_env(root)
    assert app["ZBUI_AUTH_ALGORITHMS"] == '["RS256","ES256"]'
    assert app["ZBUI_AUTH_JWKS_URL"] == "https://team.example.com/cdn-cgi/access/certs"
    no_zbui_env.delenv("ZBUI_MQTT_PORT")
    v = build_verifier(_load_settings(root, no_zbui_env))
    assert isinstance(v, JwtHeaderVerifier)
    assert v.header == "Cf-Access-Jwt-Assertion"
    assert v.audience == "a$HOME #x ${FOO}"
    assert v.issuer == "https://team.example.com"
    assert v.algorithms == ["RS256", "ES256"]
    assert v.email_claim == "upn"


@pytest.mark.parametrize(
    ("change", "name"),
    [
        ({"AUTH_JWKS_URL": ""}, "ZBUI_AUTH_JWKS_URL"),
        ({"AUTH_AUDIENCE": ""}, "ZBUI_AUTH_AUDIENCE"),
        ({"AUTH_JWKS_URL": "http://team.example.com/certs"}, "ZBUI_AUTH_JWKS_URL"),
        ({"AUTH_JWKS_URL": "HTTP://team.example.com/certs"}, "ZBUI_AUTH_JWKS_URL"),
        ({"AUTH_JWKS_URL": "https:///certs"}, "ZBUI_AUTH_JWKS_URL"),
        ({"AUTH_JWKS_URL": "https://:443/certs"}, "ZBUI_AUTH_JWKS_URL"),
    ],
)
@pytest.mark.example_config
def test_jwt_header_needs_an_https_key_set_and_an_audience(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_zbui_env, change: dict[str, str], name: str
) -> None:
    _refused(tmp_path, _set(JWT_ENV, **change), capsys, name)


@pytest.mark.parametrize(
    ("base", "change", "name", "verifier"),
    [
        (ENV, {"AUTH_JWKS_URL": "https://x.example.com/certs"}, "ZBUI_AUTH_JWKS_URL", "jwt-header"),
        (ENV, {"AUTH_ALGORITHMS": "RS256"}, "ZBUI_AUTH_ALGORITHMS", "jwt-header"),
        (JWT_ENV, {"AUTH_LAN_CIDRS": "10.0.0.0/8"}, "ZBUI_AUTH_LAN_CIDRS", "lan-only"),
        (JWT_ENV, {"AUTH_LAN_EMAIL": "me@lan.invalid"}, "ZBUI_AUTH_LAN_EMAIL", "lan-only"),
    ],
)
@pytest.mark.example_config
def test_a_setting_for_another_verifier_is_refused(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_zbui_env, base: str, change: dict[str, str], name: str, verifier: str
) -> None:
    _refused(tmp_path, _set(base, **change), capsys, name, verifier)


@pytest.mark.example_config
def test_an_empty_setting_for_another_verifier_is_unset(tmp_path: Path, no_zbui_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, ENV + "ZBUI_AUTH_JWKS_URL=\n")
    assert run(root) == 0
    assert _app_env(root)["ZBUI_AUTH_JWKS_URL"].startswith("https://zbui.localhost/")


@pytest.mark.example_config
def test_general_settings_pass_through_and_unset_ones_stay_out(tmp_path: Path, no_zbui_env) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "set").mkdir()
    root = _repo(tmp_path / "set", ENV + "".join(f"{k}={v}\n" for k, v in GENERAL.items()))
    assert run(root) == 0
    app = _app_env(root)
    assert {k: app[k] for k in GENERAL} == GENERAL

    for n, env in enumerate((ENV, ENV + "".join(f"{k}=\n" for k in GENERAL))):
        (tmp_path / f"unset{n}").mkdir()
        root = _repo(tmp_path / f"unset{n}", env)
        assert run(root) == 0
        assert not GENERAL.keys() & _app_env(root).keys()

    (tmp_path / "list").mkdir()
    root = _repo(tmp_path / "list", _set(JWT_ENV, AUTH_ALGORITHMS=" RS256 , ,ES256"))
    assert run(root) == 0
    assert _app_env(root)["ZBUI_AUTH_ALGORITHMS"] == '["RS256","ES256"]'


@pytest.mark.parametrize(
    ("base", "change", "name"),
    [
        (ENV, {"LOG_LEVEL": "verbose"}, "ZBUI_LOG_LEVEL"),
        (ENV, {"COMMAND_MAX_SENDS": "0"}, "ZBUI_COMMAND_MAX_SENDS"),
        (ENV, {"REMOTE_LIMIT": "0"}, "ZBUI_REMOTE_LIMIT"),
        (ENV, {"METRICS_ENABLED": "maybe"}, "ZBUI_METRICS_ENABLED"),
        (ENV, {"AUTH_VERIFIER": "bogus"}, "ZBUI_AUTH_VERIFIER"),
        (JWT_ENV, {"AUTH_ALGORITHMS": "HS256"}, "ZBUI_AUTH_ALGORITHMS"),
        (JWT_ENV, {"AUTH_ALGORITHMS": "none"}, "ZBUI_AUTH_ALGORITHMS"),
        (JWT_ENV, {"AUTH_ALGORITHMS": ","}, "ZBUI_AUTH_ALGORITHMS"),
        (JWT_ENV, {"AUTH_AUDIENCE": '"it\'s"'}, "ZBUI_AUTH_AUDIENCE"),
        (JWT_ENV, {"AUTH_AUDIENCE": "aud\\"}, "ZBUI_AUTH_AUDIENCE"),
        (LAN_ENV, {"AUTH_LAN_CIDRS": "10.0.0.0/33"}, "ZBUI_AUTH_LAN_CIDRS"),
        (LAN_ENV, {"AUTH_LAN_CIDRS": "0.0.0.0/0"}, "ZBUI_AUTH_LAN_CIDRS"),
        (LAN_ENV, {"AUTH_LAN_CIDRS": "8.8.8.0/24"}, "ZBUI_AUTH_LAN_CIDRS"),
        (LAN_ENV, {"AUTH_LAN_CIDRS": "10.0.0.1/8"}, "ZBUI_AUTH_LAN_CIDRS"),
        (LAN_ENV, {"AUTH_LAN_CIDRS": ","}, "ZBUI_AUTH_LAN_CIDRS"),
    ],
)
@pytest.mark.example_config
def test_a_value_the_app_would_refuse_fails_setup(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_zbui_env, base: str, change: dict[str, str], name: str
) -> None:
    _refused(tmp_path, _set(base, **change), capsys, name)


@pytest.mark.example_config
def test_lan_only_settings_reach_the_verifier(tmp_path: Path, no_zbui_env) -> None:  # type: ignore[no-untyped-def]
    env = _set(LAN_ENV, AUTH_LAN_CIDRS="192.168.1.0/24, fd00::/8", AUTH_LAN_EMAIL="me@lan.invalid")
    root = _repo(tmp_path, env)
    assert run(root) == 0
    v = build_verifier(_load_settings(root, no_zbui_env))
    assert isinstance(v, LanOnlyVerifier)
    assert v.nets == [ipaddress.ip_network("192.168.1.0/24"), ipaddress.ip_network("fd00::/8")]
    assert v.email == "me@lan.invalid"


@pytest.mark.example_config
def test_tunnel_mode_serves_plain_http_and_fetches_keys_over_it(
    tmp_path: Path, no_zbui_env
) -> None:  # type: ignore[no-untyped-def]
    env = (
        "ZBUI_DOMAIN=zbui.example.org\nZBUI_TLS=tunnel\nZBUI_CLOUDFLARE_TUNNEL_TOKEN=t0ken\n"
        "ZBUI_IDP_PROVIDER=google\nZBUI_IDP_CLIENT_ID=abc\nZBUI_IDP_CLIENT_SECRET=s3cret\n"
    )
    root = _repo(tmp_path, env)
    assert run(root) == 0
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert pom["address"] == ":80" and pom["insecure_server"] is True
    assert not {"autocert", "certificates", "http_redirect_addr"} & pom.keys()
    app = _app_env(root)
    assert app["ZBUI_AUTH_JWKS_URL"] == "http://zbui.example.org/.well-known/pomerium/jwks.json"
    assert "ZBUI_AUTH_JWKS_CA_FILE" not in app
    assert app["ZBUI_PUBLIC_URL"] == "https://zbui.example.org"


# ---------------------------------------------------------------- the renderer's base (docs/specs/users-in-zbui.md)
@pytest.mark.example_config
def test_setup_writes_the_renderers_base_without_secrets(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    path = root / "data/pomerium-base/base.json"
    base = json.loads(path.read_text())
    assert base["verifier"] == "pomerium" and base["domain"] == "zbui.localhost"
    assert {"email": "you@example.com", "role": "admin"} in base["users"]
    text = path.read_text()
    env = (root / "secrets/pomerium.env").read_text().splitlines()
    secrets = [line.split("=", 1)[1] for line in env if "=" in line]
    secrets += [p.read_text().strip() for p in (root / "secrets").iterdir() if p.is_file()]
    for s in secrets:
        if len(s) >= 6:
            assert s not in text
    assert "s3cret" not in text
    assert (root / "data/app/users").is_dir() and (root / "data/pomerium-base").is_dir()
    assert (root / "data/pomerium/config.yaml").read_text().startswith(pomerium.HEADER)


@pytest.mark.example_config
def test_setup_renders_what_the_renderer_does(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    (root / "data/app/users").mkdir(parents=True)
    listed = {"users": [{"email": "new@example.com", "role": "viewer"}]}
    (root / "data/app/users/users.json").write_text(json.dumps(listed))
    assert run(root) == 0
    out = root / "data/pomerium"
    assert "new@example.com" in (out / "config.yaml").read_text()
    assert pomerium.render_once(root / "data/pomerium-base", root / "data/app/users", out) is False


@pytest.mark.example_config
def test_another_verifiers_base_names_only_the_verifier(tmp_path: Path) -> None:
    root = _repo(tmp_path, LAN_ENV)
    assert run(root) == 0
    assert json.loads((root / "data/pomerium-base/base.json").read_text()) == {
        "verifier": "lan-only"
    }
