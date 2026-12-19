# SPDX-License-Identifier: Apache-2.0
import base64
import hashlib
import ipaddress
import json
import os
import re
import shutil
from pathlib import Path

import pytest
import yaml

from sensable import pomerium
from sensable.auth import JwtHeaderVerifier, LanOnlyVerifier, build_verifier
from sensable.config import Settings
from sensable.setup import CORE_KEYS, mosquitto_hash, parse_env
from sensable.setup import run as setup_run

from .conftest import REPO
from .transports import TRANSPORTS


def run(root: Path, *, check: bool = False) -> int:
    """Setup with the throwaway transports installed and no others."""
    return setup_run(root, transports=TRANSPORTS, check=check)


def _repo(tmp_path: Path, env: str) -> Path:
    (tmp_path / "config").mkdir()
    shutil.copy(REPO / "config" / "sensable.example.yaml", tmp_path / "config" / "sensable.yaml")
    (tmp_path / "deploy" / "mosquitto").mkdir(parents=True)
    shutil.copy(REPO / "deploy/mosquitto/mosquitto.conf", tmp_path / "deploy/mosquitto")
    (tmp_path / "deploy" / "ingress").mkdir(parents=True)
    shutil.copy(REPO / "deploy/ingress/nginx.conf.template", tmp_path / "deploy/ingress")
    (tmp_path / ".env").write_text(env)
    return tmp_path


def _inputs_sha256(root: Path, rels: list[str]) -> str:
    h = hashlib.sha256()
    for rel in rels:
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    return h.hexdigest()


APP_INPUTS = ["config/sensable.yaml"]
MOSQUITTO_INPUTS = [
    "data/mosquitto/config/passwd",
    "data/mosquitto/config/acl",
    "deploy/mosquitto/mosquitto.conf",
]


ENV = """COMPOSE_PROFILES=dev
SENSABLE_DOMAIN=sensable.localhost
SENSABLE_TLS=local
SENSABLE_IDP_PROVIDER=google
SENSABLE_IDP_CLIENT_ID=abc
SENSABLE_IDP_CLIENT_SECRET="s3cret # not a comment"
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
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert pom["authenticate_service_url"] == "https://auth.sensable.localhost"
    main = pom["routes"][-1]
    assert main["policy"][0]["allow"]["or"] == [{"email": {"is": "you@example.com"}}]
    assert (root / "secrets/pomerium_idp_client_secret").read_text() == "s3cret # not a comment"
    assert (root / "secrets").stat().st_mode & 0o077 == 0


def _database_url(root: Path) -> str:
    return parse_env(root / "data/app.env")["SENSABLE_DATABASE_URL"]


@pytest.mark.example_config
def test_timescale_names_default_to_sensable(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=dev,timescale"))
    assert run(root) == 0
    pw = (root / "secrets/postgres_password.txt").read_text().strip()
    assert _database_url(root) == "postgresql+asyncpg://sensable@timescale:5432/sensable"
    assert (root / "secrets/pgpass").read_text() == f"timescale:5432:sensable:sensable:{pw}\n"


@pytest.mark.example_config
def test_timescale_names_come_from_the_settings(tmp_path: Path) -> None:
    env = ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=dev,timescale")
    root = _repo(tmp_path, env + "SENSABLE_POSTGRES_USER=olduser\nSENSABLE_POSTGRES_DB=olddb\n")
    assert run(root) == 0
    pw = (root / "secrets/postgres_password.txt").read_text().strip()
    assert _database_url(root) == "postgresql+asyncpg://olduser@timescale:5432/olddb"
    assert (root / "secrets/pgpass").read_text() == f"timescale:5432:olddb:olduser:{pw}\n"


@pytest.mark.example_config
def test_env_files_carry_a_hash_of_start_time_inputs(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    mosq_file = root / "data/mosquitto.env"
    assert mosq_file.stat().st_mode & 0o777 == 0o600
    app = parse_env(root / "data/app.env")["SENSABLE_INPUTS_SHA256"]
    mosq = parse_env(mosq_file)["SENSABLE_INPUTS_SHA256"]
    assert app == _inputs_sha256(root, APP_INPUTS)
    assert mosq == _inputs_sha256(root, MOSQUITTO_INPUTS)

    cfg = root / "config/sensable.yaml"
    cfg.write_text(cfg.read_text().replace("name: My Garden", "name: Other Garden"))
    assert run(root) == 0
    app2 = parse_env(root / "data/app.env")["SENSABLE_INPUTS_SHA256"]
    assert app2 != app and app2 == _inputs_sha256(root, APP_INPUTS)
    assert parse_env(mosq_file)["SENSABLE_INPUTS_SHA256"] == mosq

    (root / ".env").write_text(ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES="))
    assert run(root) == 0
    mosq2 = parse_env(mosq_file)["SENSABLE_INPUTS_SHA256"]
    assert mosq2 != mosq and mosq2 == _inputs_sha256(root, MOSQUITTO_INPUTS)

    conf = root / "deploy/mosquitto/mosquitto.conf"
    conf.write_text(conf.read_text() + "# changed\n")
    assert run(root) == 0
    mosq3 = parse_env(mosq_file)["SENSABLE_INPUTS_SHA256"]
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
def test_simulator_acl_covers_its_traffic_and_control_topic(tmp_path: Path) -> None:
    """The simulator publishes under the base topic and listens on ``sensable-sim/control``
    (``CONTROL_TOPIC`` in simulator/src/sensable_sim/__main__.py)."""
    root = _repo(tmp_path, ENV + "SENSABLE_TRANSPORTS=bench\n")
    run(root)
    sim = _acl_users((root / "data/mosquitto/config/acl").read_text())["simulator"]
    assert sim == ["topic readwrite bench/#", "topic readwrite sensable-sim/#"]


@pytest.mark.example_config
def test_disabling_simulator_removes_its_account(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    run(root)
    (root / ".env").write_text(ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES="))
    run(root)
    assert "simulator" not in (root / "data/mosquitto/config/passwd").read_text()
    assert "user simulator" not in (root / "data/mosquitto/config/acl").read_text()


@pytest.mark.example_config
def test_invalid_env_fails_fast(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    root = _repo(
        tmp_path,
        "SENSABLE_TLS=acme\nSENSABLE_DOMAIN=sensable.localhost\nSENSABLE_TRANSPORTS=bench\n"
        "SENSABLE_BENCH_CHANNEL=x\n",
    )
    assert run(root) == 2
    err = capsys.readouterr().err
    assert "SENSABLE_IDP_CLIENT_ID is required" in err
    assert "SENSABLE_BENCH_CHANNEL must be a number" in err and "real public domain" in err


PROXY_ENV = """COMPOSE_PROFILES=
COMPOSE_FILE=compose.yaml:compose.proxy.yaml
SENSABLE_DOMAIN=sensable.example.org
SENSABLE_TLS=proxy
SENSABLE_HTTPS_PORT=18443
SENSABLE_IDP_PROVIDER=google
SENSABLE_IDP_CLIENT_ID=abc
SENSABLE_IDP_CLIENT_SECRET=s3cret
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
    assert pom["authenticate_service_url"] == "https://auth.sensable.example.org"
    app = _app_env(root)
    assert app["SENSABLE_PUBLIC_URL"] == "https://sensable.example.org"
    assert app["SENSABLE_AUTH_JWKS_URL"] == "http://pomerium/.well-known/pomerium/jwks.json"
    assert "SENSABLE_AUTH_JWKS_CA_FILE" not in app
    assert "setup ok: https://sensable.example.org (tls=proxy," in capsys.readouterr().out
    assert not (root / "data/certs/ca.crt").exists()


@pytest.mark.parametrize(
    ("tls", "domain", "extra"),
    [
        ("local", "sensable.localhost", ""),
        ("acme", "sensable.example.org", ""),
        ("tunnel", "sensable.example.org", "SENSABLE_CLOUDFLARE_TUNNEL_TOKEN=t0ken\n"),
    ],
)
@pytest.mark.example_config
def test_the_public_url_has_no_port_whatever_the_host_port(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, tls: str, domain: str, extra: str
) -> None:
    env = (
        f"SENSABLE_DOMAIN={domain}\nSENSABLE_TLS={tls}\nSENSABLE_HTTPS_PORT=8443\nSENSABLE_IDP_PROVIDER=google\n"
        f"SENSABLE_IDP_CLIENT_ID=abc\nSENSABLE_IDP_CLIENT_SECRET=s3cret\n{extra}"
    )
    root = _repo(tmp_path, env)
    assert run(root) == 0
    app = _app_env(root)
    assert app["SENSABLE_PUBLIC_URL"] == app["SENSABLE_VAPID_SUBJECT"] == f"https://{domain}"
    assert f"setup ok: https://{domain} (tls={tls}," in capsys.readouterr().out


@pytest.mark.example_config
def test_proxy_mode_without_the_overlay_is_refused(tmp_path: Path, capsys, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # Only .env counts: ./sensable passes Compose the COMPOSE_FILE from .env, never the shell's.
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
def _local_env(domain: str = "sensable.localhost", **extra: str) -> str:
    """With the bench transport enabled, whose certificate name is ``bench.<domain>``."""
    env = ENV.replace("SENSABLE_DOMAIN=sensable.localhost", f"SENSABLE_DOMAIN={domain}")
    env += "SENSABLE_TRANSPORTS=bench\n"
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
    (root / ".env").write_text(_local_env("sensable.home.arpa"))
    assert run(root) == 0
    after = _ca_files(root)
    assert after["data/certs/ca.crt"] != before["data/certs/ca.crt"]
    assert after["secrets/local-ca.key"] != before["secrets/local-ca.key"]
    assert _permitted(root) == ["sensable.home.arpa"]
    assert _verify_every_name(root) == [
        "auth.sensable.home.arpa",
        "bench.sensable.home.arpa",
        "sensable.home.arpa",
    ]
    (note,) = _ca_notes(capsys.readouterr().out)
    assert "replaced local CA" in note
    assert "auth.sensable.home.arpa, bench.sensable.home.arpa, sensable.home.arpa" in note
    assert "trust the new data/certs/ca.crt" in note and "./sensable restart" in note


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
    names = ["auth.sensable.home.arpa", "bench.sensable.home.arpa", "sensable.home.arpa"]
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sensable.home.arpa")]))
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
    (root / ".env").write_text(_local_env("sensable.home.arpa"))
    assert run(root) == 0
    assert _permitted(root) == ["sensable.home.arpa"]
    assert _verify_every_name(root) == names


@pytest.mark.parametrize(
    ("extra", "outside"),
    [
        ({"SENSABLE_AUTH_DOMAIN": "login.localhost"}, "login.localhost"),
        # A shared suffix without a label boundary is not under the domain.
        ({"SENSABLE_LOCAL_CERT_EXTRA_NAMES": "mysensable.localhost"}, "mysensable.localhost"),
    ],
    ids=["auth", "suffix-not-a-label"],
)
@pytest.mark.example_config
def test_fresh_ca_covers_a_name_outside_the_domain(
    tmp_path: Path, extra: dict[str, str], outside: str
) -> None:
    root = _repo(tmp_path, _local_env(**extra))
    assert run(root) == 0
    assert _permitted(root) == sorted([outside, "sensable.localhost"])
    assert outside in _verify_every_name(root)


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"SENSABLE_AUTH_DOMAIN": "Auth.SENSABLE.localhost"},
        {"SENSABLE_LOCAL_CERT_EXTRA_NAMES": "idp.sensable.localhost"},
    ],
    ids=["defaults", "auth-uppercase", "extra-under-domain"],
)
@pytest.mark.example_config
def test_ca_permits_only_the_domain_when_every_name_is_under_it(
    tmp_path: Path, extra: dict[str, str]
) -> None:
    root = _repo(tmp_path, _local_env(**extra))
    assert run(root) == 0
    assert _permitted(root) == ["sensable.localhost"]
    _verify_every_name(root)


@pytest.mark.example_config
def test_extra_name_under_the_domain_keeps_the_ca(tmp_path: Path) -> None:
    root = _repo(tmp_path, _local_env())
    assert run(root) == 0
    before = _ca_files(root)
    (root / ".env").write_text(_local_env(SENSABLE_LOCAL_CERT_EXTRA_NAMES="idp.sensable.localhost"))
    assert run(root) == 0
    after = _ca_files(root)
    assert after["data/certs/ca.crt"] == before["data/certs/ca.crt"]
    assert after["data/certs/server.crt"] != before["data/certs/server.crt"]
    assert "idp.sensable.localhost" in _verify_every_name(root)


@pytest.mark.example_config
def test_removing_an_outside_name_keeps_the_ca(tmp_path: Path) -> None:
    root = _repo(tmp_path, _local_env(SENSABLE_LOCAL_CERT_EXTRA_NAMES="sensable.home.arpa"))
    assert run(root) == 0
    assert _permitted(root) == ["sensable.home.arpa", "sensable.localhost"]
    ca = (root / "data/certs/ca.crt").read_bytes()
    (root / ".env").write_text(_local_env())
    assert run(root) == 0
    assert (root / "data/certs/ca.crt").read_bytes() == ca
    assert "sensable.home.arpa" not in _verify_every_name(root)


@pytest.mark.example_config
def test_rerun_with_an_outside_name_changes_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path, _local_env(SENSABLE_AUTH_DOMAIN="login.localhost"))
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
    assert "replaced outdated local CA" in note and "./sensable restart" in note
    assert _permitted(root) == ["sensable.localhost"]
    _verify_every_name(root)


# ---------------------------------------------------------------- app settings from .env (docs/specs/env-passthrough.md)
JWT_ENV = """SENSABLE_DOMAIN=sensable.localhost
SENSABLE_TLS=local
SENSABLE_AUTH_VERIFIER=jwt-header
SENSABLE_AUTH_JWKS_URL=https://team.example.com/cdn-cgi/access/certs
SENSABLE_AUTH_AUDIENCE=aud-tag
SENSABLE_AUTH_JWT_HEADER=Cf-Access-Jwt-Assertion
"""
LAN_ENV = """COMPOSE_PROFILES=dev
SENSABLE_DOMAIN=sensable.localhost
SENSABLE_TLS=local
SENSABLE_AUTH_VERIFIER=lan-only
SENSABLE_HTTPS_BIND=127.0.0.1
SENSABLE_HTTP_BIND=127.0.0.1
"""
GENERAL = {
    "SENSABLE_LOG_LEVEL": "debug",
    "SENSABLE_METRICS_ENABLED": "true",
    "SENSABLE_API_DOCS_ENABLED": "true",
    "SENSABLE_COMMAND_RESEND_AFTER": "7.5",
    "SENSABLE_COMMAND_MAX_SENDS": "5",
    "SENSABLE_REMOTE_RESEND_AFTER": "30",
    "SENSABLE_REMOTE_MAX_SENDS": "4",
    "SENSABLE_REMOTE_LIMIT": "3600",
}


@pytest.fixture
def no_sensable_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for k in list(os.environ):
        if k.startswith("SENSABLE_"):
            monkeypatch.delenv(k)
    return monkeypatch


def _set(env: str, **values: str) -> str:
    """``env`` with each ``values`` key replaced or appended (key ``X`` is written ``SENSABLE_X``)."""
    lines = [
        ln
        for ln in env.splitlines()
        if ln.split("=", 1)[0] not in {f"SENSABLE_{k}" for k in values}
    ]
    return "\n".join(lines + [f"SENSABLE_{k}={v}" for k, v in values.items()]) + "\n"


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
def test_jwt_header_settings_reach_the_verifier(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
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
    assert app["SENSABLE_AUTH_ALGORITHMS"] == '["RS256","ES256"]'
    assert app["SENSABLE_AUTH_JWKS_URL"] == "https://team.example.com/cdn-cgi/access/certs"
    v = build_verifier(_load_settings(root, no_sensable_env))
    assert isinstance(v, JwtHeaderVerifier)
    assert v.header == "Cf-Access-Jwt-Assertion"
    assert v.audience == "a$HOME #x ${FOO}"
    assert v.issuer == "https://team.example.com"
    assert v.algorithms == ["RS256", "ES256"]
    assert v.email_claim == "upn"


@pytest.mark.parametrize(
    ("change", "name"),
    [
        ({"AUTH_JWKS_URL": ""}, "SENSABLE_AUTH_JWKS_URL"),
        ({"AUTH_AUDIENCE": ""}, "SENSABLE_AUTH_AUDIENCE"),
        ({"AUTH_JWKS_URL": "http://team.example.com/certs"}, "SENSABLE_AUTH_JWKS_URL"),
        ({"AUTH_JWKS_URL": "HTTP://team.example.com/certs"}, "SENSABLE_AUTH_JWKS_URL"),
        ({"AUTH_JWKS_URL": "https:///certs"}, "SENSABLE_AUTH_JWKS_URL"),
        ({"AUTH_JWKS_URL": "https://:443/certs"}, "SENSABLE_AUTH_JWKS_URL"),
    ],
)
@pytest.mark.example_config
def test_jwt_header_needs_an_https_key_set_and_an_audience(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_sensable_env, change: dict[str, str], name: str
) -> None:
    _refused(tmp_path, _set(JWT_ENV, **change), capsys, name)


@pytest.mark.parametrize(
    ("base", "change", "name", "verifier"),
    [
        (
            ENV,
            {"AUTH_JWKS_URL": "https://x.example.com/certs"},
            "SENSABLE_AUTH_JWKS_URL",
            "jwt-header",
        ),
        (ENV, {"AUTH_ALGORITHMS": "RS256"}, "SENSABLE_AUTH_ALGORITHMS", "jwt-header"),
        (JWT_ENV, {"AUTH_LAN_EMAIL": "me@lan.invalid"}, "SENSABLE_AUTH_LAN_EMAIL", "lan-only"),
    ],
)
@pytest.mark.example_config
def test_a_setting_for_another_verifier_is_refused(  # type: ignore[no-untyped-def]
    tmp_path: Path,
    capsys,
    no_sensable_env,
    base: str,
    change: dict[str, str],
    name: str,
    verifier: str,
) -> None:
    _refused(tmp_path, _set(base, **change), capsys, name, verifier)


@pytest.mark.example_config
def test_an_empty_setting_for_another_verifier_is_unset(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, ENV + "SENSABLE_AUTH_JWKS_URL=\n")
    assert run(root) == 0
    assert _app_env(root)["SENSABLE_AUTH_JWKS_URL"].startswith("https://sensable.localhost/")


@pytest.mark.example_config
def test_general_settings_pass_through_and_unset_ones_stay_out(
    tmp_path: Path, no_sensable_env
) -> None:  # type: ignore[no-untyped-def]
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
    assert _app_env(root)["SENSABLE_AUTH_ALGORITHMS"] == '["RS256","ES256"]'


@pytest.mark.example_config
def test_enabled_transports_pass_to_the_app_as_a_json_array(
    tmp_path: Path, no_sensable_env
) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, ENV + "SENSABLE_TRANSPORTS= bench , ,bench_other\n")
    assert run(root) == 0
    assert _app_env(root)["SENSABLE_TRANSPORTS"] == '["bench","bench_other"]'


@pytest.mark.parametrize(
    ("base", "change", "name"),
    [
        (ENV, {"LOG_LEVEL": "verbose"}, "SENSABLE_LOG_LEVEL"),
        (ENV, {"COMMAND_MAX_SENDS": "0"}, "SENSABLE_COMMAND_MAX_SENDS"),
        (ENV, {"REMOTE_LIMIT": "0"}, "SENSABLE_REMOTE_LIMIT"),
        (ENV, {"METRICS_ENABLED": "maybe"}, "SENSABLE_METRICS_ENABLED"),
        (ENV, {"AUTH_VERIFIER": "bogus"}, "SENSABLE_AUTH_VERIFIER"),
        (JWT_ENV, {"AUTH_ALGORITHMS": "HS256"}, "SENSABLE_AUTH_ALGORITHMS"),
        (JWT_ENV, {"AUTH_ALGORITHMS": "none"}, "SENSABLE_AUTH_ALGORITHMS"),
        (JWT_ENV, {"AUTH_ALGORITHMS": ","}, "SENSABLE_AUTH_ALGORITHMS"),
        (JWT_ENV, {"AUTH_AUDIENCE": '"it\'s"'}, "SENSABLE_AUTH_AUDIENCE"),
        (JWT_ENV, {"AUTH_AUDIENCE": "aud\\"}, "SENSABLE_AUTH_AUDIENCE"),
    ],
)
@pytest.mark.example_config
def test_a_value_the_app_would_refuse_fails_setup(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_sensable_env, base: str, change: dict[str, str], name: str
) -> None:
    _refused(tmp_path, _set(base, **change), capsys, name)


@pytest.mark.example_config
def test_lan_only_settings_reach_the_verifier(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, _set(LAN_ENV, AUTH_LAN_EMAIL="me@lan.invalid"))
    assert run(root) == 0
    v = build_verifier(_load_settings(root, no_sensable_env))
    assert isinstance(v, LanOnlyVerifier)
    assert v.nets == [ipaddress.ip_network(c) for c in Settings().auth_lan_cidrs]
    assert v.email == "me@lan.invalid"


# ---------------------------------------------------------------- lan-only in the stack (docs/specs/lan-only-stack.md)
def _refused_for_lan_only(tmp_path: Path, env: str, capsys, name: str) -> None:  # type: ignore[no-untyped-def]
    """Refused with an error that names ``name`` and lan-only, and only that error."""
    root = _repo(tmp_path, env)
    assert run(root) == 2
    errors = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("  - ")]
    assert len(errors) == 1, errors
    assert name in errors[0] and "lan-only" in errors[0], errors
    assert not (root / "data/app.env").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"TLS": "acme", "DOMAIN": "sensable.example.com"},
        {"TLS": "tunnel", "CLOUDFLARE_TUNNEL_TOKEN": "t0ken"},
    ],
)
@pytest.mark.example_config
def test_lan_only_refuses_a_tls_mode_for_the_internet(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_sensable_env, change: dict[str, str]
) -> None:
    _refused_for_lan_only(tmp_path, _set(LAN_ENV, **change), capsys, "SENSABLE_TLS")


@pytest.mark.example_config
def test_lan_only_refuses_the_proxy_tls_mode(tmp_path: Path, capsys, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    env = _set(LAN_ENV, TLS="proxy") + "COMPOSE_FILE=compose.yaml:compose.proxy.yaml\n"
    root = _repo(tmp_path, env)
    assert run(root) == 2
    err = capsys.readouterr().err
    assert "SENSABLE_TLS" in err and "COMPOSE_FILE" in err and "lan-only" in err, err


@pytest.mark.parametrize("name", ["SENSABLE_HTTPS_BIND", "SENSABLE_HTTP_BIND"])
@pytest.mark.parametrize(
    "value",
    [None, "", "0.0.0.0", "::", "8.8.8.8", "sensable.example", "[::1]"],  # noqa: S104 (refused binds)
)
@pytest.mark.example_config
def test_lan_only_refuses_a_bind_that_is_not_loopback_or_private(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_sensable_env, name: str, value: str | None
) -> None:
    lines = [ln for ln in LAN_ENV.splitlines() if not ln.startswith(name + "=")]
    if value is not None:
        lines.append(f"{name}={value}")
    _refused_for_lan_only(tmp_path, "\n".join(lines) + "\n", capsys, name)


@pytest.mark.parametrize("value", ["127.0.0.1", "192.168.1.10", "::1", "fd00::5"])
@pytest.mark.example_config
def test_lan_only_accepts_a_loopback_or_private_bind(  # type: ignore[no-untyped-def]
    tmp_path: Path, no_sensable_env, value: str
) -> None:
    root = _repo(tmp_path, _set(LAN_ENV, HTTPS_BIND=value, HTTP_BIND=value))
    assert run(root) == 0


@pytest.mark.parametrize("profiles", ["dev,tunnel", "*"])
@pytest.mark.example_config
def test_lan_only_refuses_the_tunnel_profile(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_sensable_env, profiles: str
) -> None:
    env = LAN_ENV.replace("COMPOSE_PROFILES=dev", f"COMPOSE_PROFILES={profiles}")
    _refused_for_lan_only(tmp_path, env, capsys, "COMPOSE_PROFILES")


@pytest.mark.example_config
def test_lan_only_refuses_the_proxy_overlay(tmp_path: Path, capsys, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    env = LAN_ENV + "COMPOSE_FILE=compose.yaml:compose.proxy.yaml\n"
    _refused_for_lan_only(tmp_path, env, capsys, "COMPOSE_FILE")


@pytest.mark.example_config
def test_a_public_bind_is_still_fine_for_pomerium(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    every = "0.0.0.0"  # noqa: S104 (the bind under test)
    root = _repo(tmp_path, _set(ENV, HTTPS_BIND=every, HTTP_BIND=every))
    assert run(root) == 0


@pytest.mark.example_config
def test_the_lan_networks_are_not_a_setting(tmp_path: Path, capsys, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    _refused(
        tmp_path,
        _set(LAN_ENV, AUTH_LAN_CIDRS="10.0.0.0/8"),
        capsys,
        "SENSABLE_AUTH_LAN_CIDRS is not a setting",
    )


@pytest.mark.example_config
def test_lan_only_pomerium_serves_every_route_without_sign_in(  # type: ignore[no-untyped-def]
    tmp_path: Path, no_sensable_env
) -> None:
    # An IdP secret left in .env from an earlier sign-in setup does not reach Pomerium.
    env = _set(LAN_ENV, IDP_CLIENT_SECRET="left-over")
    root = _repo(tmp_path, env + "SENSABLE_TRANSPORTS=bench\nSENSABLE_BENCH_ROUTE=true\n")
    assert run(root) == 0
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert not {"authenticate_service_url", "idp_provider", "idp_client_id"} & pom.keys()
    assert pom["address"] == ":443" and pom["http_redirect_addr"] == ":80"
    assert pom["certificates"] == [{"cert": "/certs/server.crt", "key": "/certs/server.key"}]
    routes = pom["routes"]
    assert all(r.get("allow_public_unauthenticated_access") is True for r in routes)
    assert not any("policy" in r or "pass_identity_headers" in r for r in routes)
    targets = {(r["from"], r["to"]) for r in routes}
    assert targets == {
        ("https://sensable.localhost", "http://ingress:8000"),
        ("https://bench.sensable.localhost", "http://bench:80"),
    }
    events = next(r for r in routes if r.get("path") == "/api/v1/events")
    assert events["timeout"] == "0s" and events["idle_timeout"] == "0s"
    assert (root / "secrets/pomerium_idp_client_secret").read_text() == ""
    assert json.loads((root / "data/pomerium-base/base.json").read_text()) == {
        "verifier": "lan-only",
        "domain": "sensable.localhost",
        "tls": "local",
        "routes": [
            {"host": "bench.sensable.localhost", "to": "http://bench:80", "websockets": True}
        ],
    }


@pytest.mark.example_config
def test_lan_only_replaces_an_earlier_sign_in_config(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    assert "idp_provider" in (root / "data/pomerium/config.yaml").read_text()
    # A users list Pomerium's renderer would refuse plays no part under lan-only.
    (root / "data/app/users/users.json").write_text("{not json")
    (root / ".env").write_text(LAN_ENV)
    assert run(root) == 0
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert "idp_provider" not in pom
    assert all(r.get("allow_public_unauthenticated_access") is True for r in pom["routes"])


@pytest.mark.example_config
def test_tunnel_mode_serves_plain_http_and_fetches_keys_over_it(
    tmp_path: Path, no_sensable_env
) -> None:  # type: ignore[no-untyped-def]
    env = (
        "SENSABLE_DOMAIN=sensable.example.org\nSENSABLE_TLS=tunnel\nSENSABLE_CLOUDFLARE_TUNNEL_TOKEN=t0ken\n"
        "SENSABLE_IDP_PROVIDER=google\nSENSABLE_IDP_CLIENT_ID=abc\nSENSABLE_IDP_CLIENT_SECRET=s3cret\n"
    )
    root = _repo(tmp_path, env)
    assert run(root) == 0
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert pom["address"] == ":80" and pom["insecure_server"] is True
    assert not {"autocert", "certificates", "http_redirect_addr"} & pom.keys()
    app = _app_env(root)
    assert app["SENSABLE_AUTH_JWKS_URL"] == "http://pomerium/.well-known/pomerium/jwks.json"
    assert "SENSABLE_AUTH_JWKS_CA_FILE" not in app
    assert app["SENSABLE_PUBLIC_URL"] == "https://sensable.example.org"


# ---------------------------------------------------------------- the renderer's base (docs/specs/users-in-zbui.md)
@pytest.mark.example_config
def test_setup_writes_the_renderers_base_without_secrets(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    path = root / "data/pomerium-base/base.json"
    base = json.loads(path.read_text())
    assert base["verifier"] == "pomerium" and base["domain"] == "sensable.localhost"
    assert {"email": "you@example.com", "role": "admin"} in base["users"]
    text = path.read_text()
    secrets = [p.read_text().strip() for p in (root / "secrets").iterdir() if p.is_file()]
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
def test_jwt_header_pomerium_passes_every_route_but_metrics(  # type: ignore[no-untyped-def]
    tmp_path: Path, no_sensable_env
) -> None:
    """docs/specs/jwt-header-pomerium.md, criteria 1 and 3: no sign-in, no transport route."""
    env = _set(JWT_ENV, ACME_EMAIL="ops@example.test")
    root = _repo(tmp_path, env + "SENSABLE_TRANSPORTS=bench\nSENSABLE_BENCH_ROUTE=true\n")
    assert run(root) == 0
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert not {"authenticate_service_url", "idp_provider", "idp_client_id"} & pom.keys()
    app = "https://sensable.localhost"
    assert [(r["from"], r.get("prefix") or r.get("path")) for r in pom["routes"]] == [
        (app, "/metrics"),
        (app, "/api/v1/events"),
        (app, None),
    ]
    assert not any("pass_identity_headers" in r for r in pom["routes"])
    assert json.loads((root / "data/pomerium-base/base.json").read_text()) == {
        "verifier": "jwt-header",
        "domain": "sensable.localhost",
        "tls": "local",
        "acme_email": "ops@example.test",
    }


@pytest.mark.example_config
def test_jwt_header_replaces_an_earlier_sign_in_config(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    """Criterion 1: a switch from pomerium leaves nothing of its sign-in config serving."""
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    assert "idp_provider" in (root / "data/pomerium/config.yaml").read_text()
    (root / "data/app/users/users.json").write_text("{not json")
    (root / ".env").write_text(JWT_ENV)
    assert run(root) == 0
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    assert not {"authenticate_service_url", "idp_provider", "idp_client_id"} & pom.keys()
    for r in pom["routes"]:
        assert "pass_identity_headers" not in r
        assert "email" not in json.dumps(r.get("policy", []))


@pytest.mark.example_config
@pytest.mark.parametrize(
    "header", [None, "", "X-Pomerium-Jwt-Assertion", "x-pomerium-jwt-assertion"]
)
def test_jwt_header_needs_the_proxys_own_header(  # type: ignore[no-untyped-def]
    tmp_path: Path, no_sensable_env, capsys, header: str | None
) -> None:
    """Criterion 5: Pomerium removes X-Pomerium-Jwt-Assertion before the app sees it."""
    env = "".join(
        ln + "\n" for ln in JWT_ENV.splitlines() if not ln.startswith("SENSABLE_AUTH_JWT_HEADER=")
    )
    if header is not None:
        env = _set(env, AUTH_JWT_HEADER=header)
    _refused(
        tmp_path,
        env,
        capsys,
        "SENSABLE_AUTH_JWT_HEADER must name your proxy's header for "
        "SENSABLE_AUTH_VERIFIER=jwt-header: Pomerium removes X-Pomerium-Jwt-Assertion",
    )


@pytest.mark.example_config
def test_setup_renders_the_ingress_for_the_default_color(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    assert (root / "data/deploy/active_color").read_text() == "blue\n"
    conf = (root / "data/ingress/nginx.conf").read_text()
    assert "@@COLOR@@" not in conf
    assert "set $upstream app-blue:8000;" in conf
    assert "worker_shutdown_timeout 30s;" in conf
    assert "client_max_body_size 25m;" in conf


@pytest.mark.example_config
def test_ingress_follows_active_color_and_setup_does_not_reset_it(tmp_path: Path) -> None:
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    # An operator cutover has moved the active color to green.
    (root / "data/deploy/active_color").write_text("green\n")
    assert run(root) == 0  # a re-run must not reset it to blue
    assert (root / "data/deploy/active_color").read_text() == "green\n"
    conf = (root / "data/ingress/nginx.conf").read_text()
    assert "set $upstream app-green:8000;" in conf
    assert "app-blue" not in conf


# ---------------------------------------------------------------- transports (docs/specs/transports.md, Phase 2c)
BENCH_ENV = ENV + "SENSABLE_TRANSPORTS=bench\n"


def _files(root: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.example_config
def test_an_enabled_transport_gets_its_part(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(
        tmp_path, _set(BENCH_ENV, BENCH_BASE_TOPIC="lab", BENCH_CHANNEL="7", BENCH_ROUTE="true")
    )
    assert run(root) == 0
    passwd = (root / "data/mosquitto/config/passwd").read_text()
    assert sorted(ln.split(":", 1)[0] for ln in passwd.splitlines()) == [
        "bench_gw",
        "healthcheck",
        "sensable",
        "simulator",
    ]
    assert (root / "secrets/mqtt_bench_gw.txt").read_text().strip()
    acl = _acl_users((root / "data/mosquitto/config/acl").read_text())
    assert acl["bench_gw"] == ["topic readwrite lab/#"]
    assert acl["sensable"] == ["topic read lab/#"]
    assert acl["simulator"] == ["topic readwrite lab/#", "topic readwrite sensable-sim/#"]
    assert acl["healthcheck"] == ["topic read $SYS/broker/uptime"]
    app = _app_env(root)
    assert app["SENSABLE_BENCH_BASE_TOPIC"] == "lab"
    assert "SENSABLE_BENCH_MAX_DEVICES" not in app and "SENSABLE_BENCH_CHANNEL" not in app
    assert "'lab'" in (root / "data/app.env").read_text()
    assert (root / "data/bench/channel.txt").read_text() == "7\n"
    base = json.loads((root / "data/pomerium-base/base.json").read_text())
    assert base["routes"] == [
        {"host": "bench.sensable.localhost", "to": "http://bench:80", "websockets": True}
    ]
    pom = yaml.safe_load((root / "data/pomerium/config.yaml").read_text())
    route = next(r for r in pom["routes"] if r["from"] == "https://bench.sensable.localhost")
    assert route["to"] == "http://bench:80" and route["allow_websockets"] is True
    assert route["policy"] == [{"allow": {"or": [{"email": {"is": "you@example.com"}}]}}]
    assert "bench.sensable.localhost" in _verify_every_name(root)


@pytest.mark.example_config
def test_a_transport_not_enabled_gets_nothing(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, _set(ENV, BENCH_ROUTE="true", BENCH_CHANNEL="x"))
    assert run(root) == 0
    passwd = (root / "data/mosquitto/config/passwd").read_text()
    assert sorted(ln.split(":", 1)[0] for ln in passwd.splitlines()) == [
        "healthcheck",
        "sensable",
        "simulator",
    ]
    acl = _acl_users((root / "data/mosquitto/config/acl").read_text())
    assert "sensable" not in acl and "bench_gw" not in acl
    assert acl["simulator"] == ["topic readwrite sensable-sim/#"]
    assert not any(k.startswith("SENSABLE_BENCH_") for k in _app_env(root))
    assert not (root / "data/bench").exists() and not (root / "data/z2m").exists()
    assert json.loads((root / "data/pomerium-base/base.json").read_text())["routes"] == []
    assert "bench.sensable.localhost" not in _verify_every_name(root)


@pytest.mark.example_config
def test_a_transport_without_a_setup_hook_gets_nothing_written(
    tmp_path: Path, no_sensable_env
) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, ENV + "SENSABLE_TRANSPORTS=bench_other\n")
    assert run(root) == 0
    assert not any(k.startswith("SENSABLE_BENCH") for k in _app_env(root))
    assert "sensable" not in _acl_users((root / "data/mosquitto/config/acl").read_text())


@pytest.mark.example_config
def test_the_apps_password_is_the_transports_shared_one(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, BENCH_ENV)
    assert run(root) == 0
    pw = (root / "secrets/transports/mosquitto.txt").read_text().strip()
    assert pw and (root / "secrets/transports/mosquitto.txt").stat().st_mode & 0o077 == 0
    assert not (root / "secrets/mqtt_sensable.txt").exists()
    line = next(
        ln
        for ln in (root / "data/mosquitto/config/passwd").read_text().splitlines()
        if ln.startswith("sensable:")
    )
    _, _, it, salt, dk = line.split(":", 1)[1].split("$")
    expect = hashlib.pbkdf2_hmac("sha512", pw.encode(), base64.b64decode(salt), int(it), 64)
    assert base64.b64decode(dk) == expect


@pytest.mark.example_config
def test_an_upgrade_rehashes_sensable_for_its_new_password(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    """The same users as before 2c, with the app's password file new and newer than passwd."""
    import time

    root = _repo(tmp_path, BENCH_ENV)
    assert run(root) == 0
    new = root / "secrets/transports/mosquitto.txt"
    new.unlink()
    time.sleep(0.01)
    assert run(root) == 0
    _check_sensable_hash(root, new.read_text().strip())


def _check_sensable_hash(root: Path, pw: str) -> None:
    line = next(
        ln
        for ln in (root / "data/mosquitto/config/passwd").read_text().splitlines()
        if ln.startswith("sensable:")
    )
    _, _, it, salt, dk = line.split(":", 1)[1].split("$")
    expect = hashlib.pbkdf2_hmac("sha512", pw.encode(), base64.b64decode(salt), int(it), 64)
    assert base64.b64decode(dk) == expect


@pytest.mark.parametrize(
    ("env", "names"),
    [
        (_set(ENV, TRANSPORTS="bench,nope"), ["nope"]),
        (ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=dev,bench"), ["bench"]),
        (_set(BENCH_ENV, BENCH_CHANNEL="x"), ["SENSABLE_BENCH_CHANNEL"]),
        (_set(BENCH_ENV, BENCH_BASE_TOPIC='"it\'s"'), ["SENSABLE_BENCH_BASE_TOPIC"]),
        (_set(BENCH_ENV, BENCH_BASE_TOPIC="lab\\"), ["SENSABLE_BENCH_BASE_TOPIC"]),
        (_set(BENCH_ENV, BENCH_MAX_DEVICES="0"), ["SENSABLE_BENCH_MAX_DEVICES"]),
        (_set(ENV, NOT_A_SETTING="1"), ["SENSABLE_NOT_A_SETTING is not a setting"]),
    ],
    ids=[
        "not-installed",
        "profile-without-transport",
        "hook-refuses",
        "quote",
        "backslash",
        "settings-model",
        "unknown-key",
    ],
)
@pytest.mark.example_config
def test_setup_and_check_refuse(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_sensable_env, env: str, names: list[str]
) -> None:
    (tmp_path / "setup").mkdir()
    _refused(tmp_path / "setup", env, capsys, *names)
    (tmp_path / "check").mkdir()
    root = _repo(tmp_path / "check", env)
    before = _files(root)
    assert run(root, check=True) == 2
    err = capsys.readouterr().err
    for name in names:
        assert name in err, err
    assert _files(root) == before and not (root / "secrets").exists()


@pytest.mark.example_config
def test_a_profile_without_its_transport_names_both(
    tmp_path: Path, capsys, no_sensable_env
) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=dev,bench"))
    assert run(root) == 2
    err = capsys.readouterr().err
    assert "profile bench" in err and "transport bench" in err


def _with_overlay() -> list:  # type: ignore[type-arg]
    """The throwaway transports, the bench's setup naming the overlay ``compose.bench.yaml``."""
    import dataclasses

    bench = TRANSPORTS[0]
    assert bench.setup is not None
    setup = dataclasses.replace(bench.setup, overlay="compose.bench.yaml")
    return [dataclasses.replace(bench, setup=setup), *TRANSPORTS[1:]]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.example_config
def test_an_overlay_without_its_transport_names_both(  # type: ignore[no-untyped-def]
    tmp_path: Path, capsys, no_sensable_env, check: bool
) -> None:
    # docs/specs/transports.md, "Reaching the broker from the network", and criterion 49.
    env = ENV + "COMPOSE_FILE=compose.yaml:compose.bench.yaml\n"
    root = _repo(tmp_path, env)
    before = _files(root)
    assert setup_run(root, transports=_with_overlay(), check=check) == 2
    err = capsys.readouterr().err
    assert "compose.bench.yaml" in err and "transport bench" in err, err
    assert _files(root) == before


@pytest.mark.example_config
def test_an_overlay_with_its_transport_enabled_is_accepted(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, BENCH_ENV + "COMPOSE_FILE=compose.yaml:compose.bench.yaml\n")
    assert setup_run(root, transports=_with_overlay(), check=True) == 0


@pytest.mark.example_config
def test_keys_outside_dotenv_or_the_prefix_are_not_checked(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    no_sensable_env.setenv("SENSABLE_NOT_A_SETTING", "1")
    root = _repo(tmp_path, ENV + "NOT_SENSABLE=1\nTZ=Europe/London\n")
    assert run(root) == 0


@pytest.mark.example_config
def test_check_runs_every_validation_and_writes_nothing(
    tmp_path: Path, capsys, no_sensable_env
) -> None:  # type: ignore[no-untyped-def]
    root = _repo(tmp_path, BENCH_ENV)
    before = _files(root)
    assert run(root, check=True) == 0
    assert _files(root) == before
    assert sorted(p.name for p in root.iterdir()) == [".env", "config", "deploy"]

    root = _repo(_fresh(tmp_path, "noid"), ENV.replace("SENSABLE_IDP_CLIENT_ID=abc\n", ""))
    assert run(root, check=True) == 2
    assert "SENSABLE_IDP_CLIENT_ID is required" in capsys.readouterr().err

    proxy = PROXY_ENV.replace("COMPOSE_FILE=compose.yaml:compose.proxy.yaml\n", "")
    root = _repo(_fresh(tmp_path, "proxy"), proxy)
    assert run(root, check=True) == 2
    assert "compose.proxy.yaml" in capsys.readouterr().err


def _fresh(tmp_path: Path, name: str) -> Path:
    (tmp_path / name).mkdir()
    return tmp_path / name


@pytest.mark.example_config
def test_a_hook_reading_a_key_outside_its_keys_fails(tmp_path: Path) -> None:
    import dataclasses

    from sensable.transports import Setup, SetupPart

    def nosy(env):  # type: ignore[no-untyped-def]
        env.get("SENSABLE_DOMAIN")
        return SetupPart()

    nosy_bench = dataclasses.replace(
        TRANSPORTS[0], setup=Setup(keys=frozenset({"SENSABLE_BENCH_CHANNEL"}), plan=nosy)
    )
    root = _repo(tmp_path, BENCH_ENV)
    with pytest.raises(KeyError, match="SENSABLE_DOMAIN"):
        setup_run(root, transports=[nosy_bench], check=True)


# ---------------------------------------------------------------- docs/specs/hardening-items.md
TUNNEL_ENV = """SENSABLE_DOMAIN=sensable.example.org
SENSABLE_TLS=tunnel
SENSABLE_CLOUDFLARE_TUNNEL_TOKEN=t0ken
SENSABLE_IDP_PROVIDER=google
SENSABLE_IDP_CLIENT_ID=abc
SENSABLE_IDP_CLIENT_SECRET=s3cret
"""


@pytest.mark.example_config
def test_setup_tightens_a_shared_env_and_check_only_warns(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    # Criterion 1.
    root = _repo(tmp_path, ENV)
    env = root / ".env"
    env.chmod(0o644)
    assert run(root, check=True) == 0
    out = capsys.readouterr()
    assert env.stat().st_mode & 0o777 == 0o644
    assert "chmod 600 .env" in out.err and "tightened" not in out.out
    assert run(root) == 0
    assert env.stat().st_mode & 0o777 == 0o600
    assert "tightened .env to 0600: it holds secrets" in capsys.readouterr().out
    assert run(root) == 0
    assert "tightened" not in capsys.readouterr().out
    assert run(root, check=True) == 0
    assert "chmod 600" not in capsys.readouterr().err


@pytest.mark.example_config
def test_the_tunnel_token_is_a_file_whose_hash_recreates_cloudflared(tmp_path: Path) -> None:
    # Criterion 2.
    root = _repo(tmp_path, TUNNEL_ENV)
    assert run(root) == 0
    token = root / "secrets/cloudflare_tunnel_token.txt"
    assert token.read_text() == "t0ken"
    assert token.stat().st_mode & 0o777 == 0o600
    hashes = root / "data/cloudflared.env"
    first = parse_env(hashes)["SENSABLE_INPUTS_SHA256"]
    assert first == _inputs_sha256(root, ["secrets/cloudflare_tunnel_token.txt"])

    (root / ".env").write_text(TUNNEL_ENV.replace("t0ken", "n3w"))
    assert run(root) == 0
    assert token.read_text() == "n3w"
    assert parse_env(hashes)["SENSABLE_INPUTS_SHA256"] != first

    (root / ".env").write_text(ENV)
    assert run(root) == 0
    assert token.read_text() == ""
    assert token.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("audience", [None, ""])
def test_jwt_header_without_an_audience_does_not_start(
    no_sensable_env, audience: str | None
) -> None:  # type: ignore[no-untyped-def]
    # Criterion 6: the app refuses it, not only setup.
    s = Settings(
        auth_verifier="jwt-header",
        auth_jwks_url="https://team.example.com/certs",
        auth_audience=audience,
    )
    with pytest.raises(ValueError, match="SENSABLE_AUTH_AUDIENCE"):
        build_verifier(s)


def test_jwt_header_without_an_issuer_starts(no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    s = Settings(
        auth_verifier="jwt-header",
        auth_jwks_url="https://team.example.com/certs",
        auth_audience="aud-tag",
    )
    v = build_verifier(s)
    assert isinstance(v, JwtHeaderVerifier) and v.issuer is None


@pytest.mark.example_config
def test_acme_fetches_the_keys_by_the_public_name_over_tls(tmp_path: Path) -> None:
    # Criterion 7: only the plain-HTTP modes move to the service's name.
    env = TUNNEL_ENV.replace("SENSABLE_TLS=tunnel", "SENSABLE_TLS=acme").replace(
        "SENSABLE_CLOUDFLARE_TUNNEL_TOKEN=t0ken\n", ""
    )
    root = _repo(tmp_path, env)
    assert run(root) == 0
    assert (
        _app_env(root)["SENSABLE_AUTH_JWKS_URL"]
        == "https://sensable.example.org/.well-known/pomerium/jwks.json"
    )


def test_the_app_images_build_args_read_only_known_env_keys() -> None:
    # ./sensable and Compose read these from the environment or .env; setup refuses a SENSABLE_ key
    # in .env that it does not know, so each one Compose reads for the app image is a core key
    # (release-0.1.0.md criterion 3). The app's build args name no transport's key.
    compose = yaml.safe_load((REPO / "compose.yaml").read_text())
    args = compose["services"]["app-blue"]["build"]["args"]
    read = {m for v in args.values() for m in re.findall(r"\$\{(SENSABLE_[A-Z0-9_]+)", str(v))}
    assert "SENSABLE_REVISION" in read and "SENSABLE_BUILD_REF" in read
    assert read <= CORE_KEYS


# ---------------------------------------------------------------- secrets as files (docs/specs/secrets-as-files.md)
POMERIUM_FILES = ("pomerium_shared_secret", "pomerium_cookie_secret", "pomerium_idp_client_secret")
TIMESCALE_ENV = ENV.replace("COMPOSE_PROFILES=dev", "COMPOSE_PROFILES=dev,timescale")


@pytest.mark.example_config
def test_the_database_password_is_only_in_the_password_file(tmp_path: Path) -> None:
    """Criterion 1."""
    root = _repo(tmp_path, TIMESCALE_ENV)
    assert run(root) == 0
    pw = (root / "secrets/postgres_password.txt").read_text().strip()
    assert pw not in (root / "data/app.env").read_text()
    pgpass = root / "secrets/pgpass"
    assert pgpass.read_text() == f"timescale:5432:sensable:sensable:{pw}\n"
    assert pgpass.stat().st_mode & 0o777 == 0o600


@pytest.mark.example_config
def test_the_password_file_escapes_colons_and_backslashes(tmp_path: Path) -> None:
    """Criterion 1."""
    root = _repo(tmp_path, TIMESCALE_ENV + "SENSABLE_POSTGRES_USER=a:b\\c\n")
    assert run(root) == 0
    pw = (root / "secrets/postgres_password.txt").read_text().strip()
    assert (root / "secrets/pgpass").read_text() == f"timescale:5432:sensable:a\\:b\\\\c:{pw}\n"


@pytest.mark.example_config
def test_under_sqlite_the_password_file_is_empty(tmp_path: Path) -> None:
    """Criterion 1."""
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    assert (root / "secrets/pgpass").read_text() == ""
    assert _database_url(root) == "sqlite+aiosqlite:////data/sensable.db"


@pytest.mark.example_config
def test_pomeriums_secrets_are_files_with_no_newline(tmp_path: Path) -> None:
    """Criterion 2."""
    root = _repo(tmp_path, ENV)
    sec = root / "secrets"
    sec.mkdir()
    old = base64.b64encode(b"x" * 32).decode()
    (sec / "pomerium_shared_secret").write_text(old + "\n")
    assert run(root) == 0
    values = {name: (sec / name).read_text() for name in POMERIUM_FILES}
    assert values["pomerium_shared_secret"] == old
    assert len(base64.b64decode(values["pomerium_cookie_secret"])) == 32
    assert values["pomerium_idp_client_secret"] == "s3cret # not a comment"
    for name in POMERIUM_FILES:
        assert (sec / name).stat().st_mode & 0o777 == 0o600
        assert not values[name].endswith("\n")


@pytest.mark.example_config
@pytest.mark.parametrize("env", [LAN_ENV, JWT_ENV], ids=["lan-only", "jwt-header"])
def test_other_verifiers_empty_the_idp_client_secret(
    tmp_path: Path, no_sensable_env, env: str
) -> None:  # type: ignore[no-untyped-def]
    """Criterion 3."""
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    (root / ".env").write_text(env)
    assert run(root) == 0
    assert (root / "secrets/pomerium_idp_client_secret").read_text() == ""


@pytest.mark.example_config
@pytest.mark.parametrize("env", [LAN_ENV, JWT_ENV], ids=["lan-only", "jwt-header"])
def test_other_verifiers_generate_the_shared_and_cookie_secrets(  # type: ignore[no-untyped-def]
    tmp_path: Path, no_sensable_env, env: str
) -> None:
    """Behavior 3; docs/specs/jwt-header-pomerium.md, criterion 7."""
    root = _repo(tmp_path, env)
    assert run(root) == 0
    for name in ("pomerium_shared_secret", "pomerium_cookie_secret"):
        assert len(base64.b64decode((root / "secrets" / name).read_text())) == 32


@pytest.mark.example_config
def test_jwt_header_keeps_the_secrets_already_generated(tmp_path: Path, no_sensable_env) -> None:  # type: ignore[no-untyped-def]
    """Behavior 3: a switch to jwt-header keeps them, so a later switch back keeps the sessions
    they signed."""
    root = _repo(tmp_path, ENV)
    assert run(root) == 0
    sec = root / "secrets"
    before = {
        n: (sec / n).read_text() for n in ("pomerium_shared_secret", "pomerium_cookie_secret")
    }
    (root / ".env").write_text(JWT_ENV)
    assert run(root) == 0
    assert {n: (sec / n).read_text() for n in before} == before


@pytest.mark.example_config
def test_the_old_env_file_goes_and_a_hash_takes_its_place(tmp_path: Path) -> None:
    """Criterion 4."""
    root = _repo(tmp_path, ENV)
    (root / "secrets").mkdir()
    (root / "secrets/pomerium.env").write_text("SHARED_SECRET=old\n")
    assert run(root) == 0
    assert not (root / "secrets/pomerium.env").exists()
    hashes = root / "data/pomerium.env"
    rels = [f"secrets/{name}" for name in POMERIUM_FILES]
    first = parse_env(hashes)["SENSABLE_INPUTS_SHA256"]
    assert first == _inputs_sha256(root, rels)
    assert hashes.stat().st_mode & 0o777 == 0o600
    (root / ".env").write_text(_set(ENV, IDP_CLIENT_SECRET="rotated"))
    assert run(root) == 0
    assert parse_env(hashes)["SENSABLE_INPUTS_SHA256"] not in (first, None)
