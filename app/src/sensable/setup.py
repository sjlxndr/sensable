# SPDX-License-Identifier: Apache-2.0
"""``sensable setup``: idempotent bootstrap.

Reads ``.env`` and ``config/sensable.yaml``, validates them, generates any missing secrets, and
renders the Mosquitto, Zigbee2MQTT and Pomerium configs under ``data/``. Safe to re-run:
existing secrets and the Zigbee network are never regenerated.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import ValidationError
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from . import pomerium
from .config import Settings, load_site_config
from .deploy import VALID_COLORS

ADAPTERS = {"ember", "zstack", "deconz", "zigate", "zboss", "ezsp", "zoh"}
INGRESS_COLOR_MARK = "@@COLOR@@"
IDPS = {"google", "github", "azure", "okta", "auth0", "cognito", "gitlab", "apple", "oidc"}
TLS_MODES = {"acme", "local", "tunnel", "proxy"}
PLAIN_HTTP_MODES = {"tunnel", "proxy"}  # TLS ends in front of Pomerium
MQTT_USERS = ("zigbee2mqtt", "sensable", "healthcheck")
# App settings an operator may set in .env, with the verifier each belongs to (None: any).
# Setup checks them against Settings and writes them to data/app.env
# (docs/specs/env-passthrough.md).
PASS_THROUGH: dict[str, str | None] = {
    "SENSABLE_LOG_LEVEL": None,
    "SENSABLE_TRANSPORTS": None,
    "SENSABLE_METRICS_ENABLED": None,
    "SENSABLE_API_DOCS_ENABLED": None,
    "SENSABLE_COMMAND_RESEND_AFTER": None,
    "SENSABLE_COMMAND_MAX_SENDS": None,
    "SENSABLE_REMOTE_RESEND_AFTER": None,
    "SENSABLE_REMOTE_MAX_SENDS": None,
    "SENSABLE_REMOTE_LIMIT": None,
    "SENSABLE_AUTH_JWKS_URL": "jwt-header",
    "SENSABLE_AUTH_AUDIENCE": "jwt-header",
    "SENSABLE_AUTH_ISSUER": "jwt-header",
    "SENSABLE_AUTH_JWT_HEADER": "jwt-header",
    "SENSABLE_AUTH_EMAIL_CLAIM": "jwt-header",
    "SENSABLE_AUTH_ALGORITHMS": "jwt-header",
    "SENSABLE_AUTH_LAN_CIDRS": "lan-only",
    "SENSABLE_AUTH_LAN_EMAIL": "lan-only",
}
LIST_SETTINGS = {"SENSABLE_AUTH_ALGORITHMS", "SENSABLE_AUTH_LAN_CIDRS", "SENSABLE_TRANSPORTS"}
_HOST_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"
)


class SetupError(Exception):
    pass


def parse_env(path: Path) -> dict[str, str]:
    """Minimal .env parser (KEY=VALUE, # comments, optional quotes), same subset Compose reads."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise SetupError(f"{path}:{n}: expected KEY=VALUE")
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        out[k.strip()] = v
    return out


def mosquitto_hash(password: str, iterations: int = 101) -> str:
    """Mosquitto 2.x password-file format: PBKDF2-SHA512, ``$7$iter$salt$hash``."""
    salt = secrets.token_bytes(12)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, iterations, 64)
    return f"$7${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


@dataclass
class Env:
    raw: dict[str, str]
    errors: list[str] = field(default_factory=list)

    def get(self, key: str, default: str | None = None, *, required: bool = False) -> str:
        v = self.raw.get(key, os.environ.get(key, default or ""))
        if required and not v:
            self.errors.append(f"{key} is required")
        return v

    def flag(self, key: str, default: bool = False) -> bool:
        return self.get(key, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Plan:
    root: Path
    domain: str
    auth_domain: str
    tls: str
    acme_email: str
    verifier: str
    idp_provider: str
    idp_client_id: str
    idp_client_secret: str
    idp_url: str
    adapter: str
    serial_port: str
    baudrate: int
    rtscts: bool
    channel: int
    base_topic: str
    simulator: bool
    timescale: bool
    postgres_user: str
    postgres_db: str
    z2m_route: bool
    z2m_domain: str
    cookie_expire: str
    users: list[dict[str, Any]]
    extra_names: list[str] = field(default_factory=list)
    app_settings: dict[str, str] = field(default_factory=dict)  # written as-is to data/app.env


def build_plan(root: Path) -> Plan:
    env = Env(parse_env(root / ".env"))
    try:
        cfg = load_site_config(root / "config" / "sensable.yaml")
    except FileNotFoundError as exc:
        raise SetupError(str(exc)) from exc
    except Exception as exc:
        raise SetupError(f"config/sensable.yaml is invalid:\n{exc}") from exc

    verifier = env.get("SENSABLE_AUTH_VERIFIER", "pomerium")
    tls = env.get("SENSABLE_TLS", "local")
    domain = env.get("SENSABLE_DOMAIN", "sensable.localhost").lower()
    if tls not in TLS_MODES:
        env.errors.append(f"SENSABLE_TLS must be one of {sorted(TLS_MODES)}")
    if not _HOST_RE.match(domain):
        env.errors.append(f"SENSABLE_DOMAIN {domain!r} is not a valid hostname")
    if tls == "acme" and domain.endswith(".localhost"):
        env.errors.append("SENSABLE_TLS=acme needs a real public domain, not *.localhost")
    if tls == "local" and not domain.endswith(".localhost"):
        print(
            f"note: local CA mode with {domain}; add it to your hosts file or DNS", file=sys.stderr
        )
    provider = env.get("SENSABLE_IDP_PROVIDER", "google")
    if verifier == "pomerium":
        if provider not in IDPS:
            env.errors.append(f"SENSABLE_IDP_PROVIDER must be one of {sorted(IDPS)}")
        env.get("SENSABLE_IDP_CLIENT_ID", required=True)
        env.get("SENSABLE_IDP_CLIENT_SECRET", required=True)
        if provider in {"oidc", "okta", "auth0", "cognito"}:
            env.get("SENSABLE_IDP_PROVIDER_URL", required=True)
        if not cfg.auth.users:
            env.errors.append("config/sensable.yaml: auth.users is empty, so nobody could sign in")
    adapter = env.get("SENSABLE_ZIGBEE_ADAPTER", "ember")
    if adapter not in ADAPTERS:
        env.errors.append(f"SENSABLE_ZIGBEE_ADAPTER must be one of {sorted(ADAPTERS)}")
    try:
        channel = int(env.get("SENSABLE_ZIGBEE_CHANNEL", "25"))
        if not 11 <= channel <= 26:
            raise ValueError
    except ValueError:
        env.errors.append("SENSABLE_ZIGBEE_CHANNEL must be 11-26")
        channel = 25
    try:
        baud = int(env.get("SENSABLE_ZIGBEE_BAUDRATE", "115200"))
    except ValueError:
        env.errors.append("SENSABLE_ZIGBEE_BAUDRATE must be a number")
        baud = 115200
    profiles = {p.strip() for p in env.get("COMPOSE_PROFILES", "").split(",") if p.strip()}
    if tls == "tunnel":
        env.get("SENSABLE_CLOUDFLARE_TUNNEL_TOKEN", required=True)
    # .env alone, not the process environment: ./sensable hands Compose the COMPOSE_FILE from .env.
    if tls == "proxy" and "compose.proxy.yaml" not in {
        Path(f).name for f in env.raw.get("COMPOSE_FILE", "").split(":")
    }:
        # Without the overlay, Compose publishes the plain-HTTP listener on 0.0.0.0:80.
        env.errors.append(
            "SENSABLE_TLS=proxy needs COMPOSE_FILE=compose.yaml:compose.proxy.yaml in .env"
        )
    app_settings = _app_settings(env, verifier)
    if env.errors:
        raise SetupError("invalid .env:\n  - " + "\n  - ".join(env.errors))

    return Plan(
        root=root,
        domain=domain,
        auth_domain=env.get("SENSABLE_AUTH_DOMAIN", f"auth.{domain}"),
        tls=tls,
        acme_email=env.get("SENSABLE_ACME_EMAIL", ""),
        verifier=verifier,
        idp_provider=provider,
        idp_client_id=env.get("SENSABLE_IDP_CLIENT_ID"),
        idp_client_secret=env.get("SENSABLE_IDP_CLIENT_SECRET"),
        idp_url=env.get("SENSABLE_IDP_PROVIDER_URL"),
        adapter=adapter,
        serial_port=env.get("SENSABLE_ZIGBEE_SERIAL_PORT", "/dev/ttyACM0"),
        baudrate=baud,
        rtscts=env.flag("SENSABLE_ZIGBEE_RTSCTS"),
        channel=channel,
        base_topic=env.get("SENSABLE_MQTT_BASE_TOPIC", "zigbee2mqtt"),
        simulator="dev" in profiles,
        timescale="timescale" in profiles,
        postgres_user=env.get("SENSABLE_POSTGRES_USER", "sensable"),
        postgres_db=env.get("SENSABLE_POSTGRES_DB", "sensable"),
        z2m_route=env.flag("SENSABLE_Z2M_PROXY_ROUTE"),
        z2m_domain=env.get("SENSABLE_Z2M_DOMAIN", f"z2m.{domain}"),
        cookie_expire=env.get("SENSABLE_SESSION_LIFETIME", "720h"),
        users=[{"email": u.email.lower(), "role": u.top_role.value} for u in cfg.auth.users],
        extra_names=[
            n.strip().lower()
            for n in env.get("SENSABLE_LOCAL_CERT_EXTRA_NAMES").split(",")
            if n.strip()
        ],
        app_settings=app_settings,
    )


class _CheckedSettings(Settings):
    """``Settings`` from keyword arguments alone: setup checks its own values, not its environment."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def _app_settings(env: Env, verifier: str) -> dict[str, str]:
    """The PASS_THROUGH values set in .env, checked as the app will check them.

    Problems go to ``env.errors``; the result maps each variable to its data/app.env value.
    """
    values: dict[str, str | list[str]] = {}
    for key, only_for in PASS_THROUGH.items():
        raw = env.get(key).strip()
        if not raw:
            continue
        if only_for is not None and verifier != only_for:
            env.errors.append(f"{key} applies only to SENSABLE_AUTH_VERIFIER={only_for}")
            continue
        if "'" in raw or raw.endswith("\\"):
            # data/app.env single-quotes every value; Compose cannot read either inside quotes.
            env.errors.append(f"{key} may not contain ' or end in \\")
            continue
        if key in LIST_SETTINGS:
            values[key] = [item.strip() for item in raw.split(",") if item.strip()]
        else:
            values[key] = raw
    if verifier == "jwt-header":
        for key in ("SENSABLE_AUTH_JWKS_URL", "SENSABLE_AUTH_AUDIENCE"):
            if not env.get(key).strip():
                env.errors.append(f"{key} is required for SENSABLE_AUTH_VERIFIER=jwt-header")
        url = values.get("SENSABLE_AUTH_JWKS_URL")
        if isinstance(url, str):
            parts = urlparse(url)
            if parts.scheme.lower() != "https" or not parts.hostname:
                env.errors.append("SENSABLE_AUTH_JWKS_URL must be an https:// URL with a host")
    model: dict[str, Any] = {k.removeprefix("SENSABLE_").lower(): v for k, v in values.items()}
    try:
        _CheckedSettings(auth_verifier=verifier, **model)
    except ValidationError as exc:
        for e in exc.errors():
            env.errors.append(f"SENSABLE_{str(e['loc'][0]).upper()}: {e['msg']}")
    return {
        k: json.dumps(v, separators=(",", ":")) if isinstance(v, list) else v
        for k, v in values.items()
    }


# ---------------------------------------------------------------- file helpers
def _write(path: Path, content: str | bytes, mode: int = 0o644) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode() if isinstance(content, str) else content
    if path.exists() and path.read_bytes() == data:
        os.chmod(path, mode)
        return False
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, mode)
    tmp.replace(path)
    return True


# Files each service reads only at start. Their hash goes into the service's env_file, so
# `docker compose up -d` recreates the service when one of them changes.
APP_INPUTS = ("config/sensable.yaml",)
MOSQUITTO_INPUTS = (
    "data/mosquitto/config/passwd",
    "data/mosquitto/config/acl",
    "deploy/mosquitto/mosquitto.conf",
)


def _inputs_sha256(root: Path, rels: tuple[str, ...]) -> str:
    h = hashlib.sha256()
    for rel in rels:
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    return h.hexdigest()


def _secret(path: Path, nbytes: int = 32) -> str:
    """Return the secret in ``path``, generating it once. Never overwrites a non-empty file."""
    if path.exists() and path.read_text().strip():
        return path.read_text().strip()
    value = secrets.token_urlsafe(nbytes)
    _write(path, value + "\n", 0o600)
    print(f"generated {path.relative_to(path.parents[1])}")
    return value


def _b64secret(path: Path) -> str:
    """32 random bytes, base64 (Pomerium's format for shared_secret / cookie_secret)."""
    if path.exists():
        return path.read_text().strip()
    value = base64.b64encode(secrets.token_bytes(32)).decode()
    _write(path, value + "\n", 0o600)
    print(f"generated {path.relative_to(path.parents[1])}")
    return value


# ---------------------------------------------------------------- renderers
def render_mosquitto(p: Plan, sec: Path) -> None:
    out = p.root / "data" / "mosquitto" / "config"
    users = list(MQTT_USERS) + (["simulator"] if p.simulator else [])
    lines = [f"{u}:{mosquitto_hash(_secret(sec / f'mqtt_{u}.txt'))}" for u in users]
    # Hashes are salted, so only rewrite when the set of users changed (keeps setup idempotent).
    passwd = out / "passwd"
    current = (
        {ln.split(":", 1)[0] for ln in passwd.read_text().splitlines()}
        if passwd.exists()
        else set()
    )
    if current != set(users) or _stale(passwd, [sec / f"mqtt_{u}.txt" for u in users]):
        _write(passwd, "\n".join(lines) + "\n", 0o600)
    b = p.base_topic
    acl = [
        "# Generated by `sensable setup`. Edit the template logic, not this file.",
        "user zigbee2mqtt",
        f"topic readwrite {b}/#",
        "",
        "user sensable",
        f"topic read {b}/#",
        # Commands only; device names may contain up to two '/'.
        f"topic write {b}/+/set",
        f"topic write {b}/+/+/set",
        f"topic write {b}/+/+/+/set",
        # Bridge requests Sensable sends, and no others (ADR-0015, ADR-0016, ADR-0022, ADR-0031).
        f"topic write {b}/bridge/request/permit_join",
        f"topic write {b}/bridge/request/device/remove",
        f"topic write {b}/bridge/request/device/rename",
        f"topic write {b}/bridge/request/device/interview",
        f"topic write {b}/bridge/request/device/configure",
        f"topic write {b}/bridge/request/device/ota_update/check",
        f"topic write {b}/bridge/request/device/ota_update/update",
        "",
        "user healthcheck",
        "topic read $SYS/broker/uptime",
        "",
    ]
    if p.simulator:
        acl += ["user simulator", f"topic readwrite {b}/#", "topic readwrite sensable-sim/#", ""]
    _write(out / "acl", "\n".join(acl), 0o600)
    _write(
        p.root / "data" / "mosquitto.env",
        "# Generated by `sensable setup`. Do not edit.\n"
        f"SENSABLE_INPUTS_SHA256={_inputs_sha256(p.root, MOSQUITTO_INPUTS)}\n",
        0o600,
    )


def _stale(target: Path, sources: list[Path]) -> bool:
    if not target.exists():
        return True
    t = target.stat().st_mtime
    return any(s.exists() and s.stat().st_mtime > t for s in sources)


def render_z2m(p: Plan, sec: Path) -> list[str]:
    z = p.root / "data" / "z2m"
    notes: list[str] = []
    secret_file = z / "secret.yaml"
    existing = yaml.safe_load(secret_file.read_text()) if secret_file.exists() else {}
    secret_vals = {
        "mqtt_password": _secret(sec / "mqtt_zigbee2mqtt.txt"),
        "frontend_auth_token": existing.get("frontend_auth_token") or secrets.token_urlsafe(24),
        # GENERATE on first start; Z2M then writes the real key back into this file.
        "network_key": existing.get("network_key", "GENERATE"),
    }
    _write(secret_file, yaml.safe_dump(secret_vals, sort_keys=False), 0o600)
    cfg_file = z / "configuration.yaml"
    if cfg_file.exists():
        cur = yaml.safe_load(cfg_file.read_text()) or {}
        ch = (cur.get("advanced") or {}).get("channel")
        if ch is not None and ch != p.channel:
            notes.append(
                f"Zigbee channel in data/z2m/configuration.yaml is {ch}, .env says {p.channel}. "
                "Not changed: changing the channel of a formed network means re-pairing devices. "
                "Edit the file yourself if you really mean it."
            )
        return notes
    conf: dict[str, Any] = {
        "version": 5,
        "homeassistant": {"enabled": False},
        "mqtt": {
            "server": "mqtt://mosquitto:1883",
            "base_topic": p.base_topic,
            "user": "zigbee2mqtt",
            "password": "!secret mqtt_password",
            "client_id": "zigbee2mqtt",
        },
        "serial": {
            "port": "/dev/zigbee",
            "adapter": p.adapter,
            "baudrate": p.baudrate,
            "rtscts": p.rtscts,
        },
        "advanced": {
            "channel": p.channel,
            "network_key": "!secret network_key",
            "pan_id": "GENERATE",
            "ext_pan_id": "GENERATE",
            "log_level": "info",
            "log_output": ["console"],
            "last_seen": "ISO_8601",
            "enable_external_js": False,
        },
        "availability": {"enabled": True},
        "frontend": {
            "enabled": True,
            "port": 8080,
            "host": "0.0.0.0",  # noqa: S104 - container side; host bind is set in compose
            "auth_token": "!secret frontend_auth_token",
        },
    }
    header = (
        "# Zigbee2MQTT configuration, created once by `sensable setup`.\n"
        "# Zigbee2MQTT edits this file itself; it is yours now. Secrets live in secret.yaml.\n"
        "# Docs: https://www.zigbee2mqtt.io/guide/configuration/\n"
    )
    _write(cfg_file, header + yaml.safe_dump(conf, sort_keys=False), 0o600)
    notes.append(f"created data/z2m/configuration.yaml (channel {p.channel}, adapter {p.adapter})")
    return notes


def pomerium_base(p: Plan) -> dict[str, Any]:
    """What the Pomerium renderer builds the config from: no secret (docs/specs/users-in-zbui.md,
    Behavior 11)."""
    if p.verifier != "pomerium":
        return {"verifier": p.verifier}
    return {
        "verifier": p.verifier,
        "domain": p.domain,
        "auth_domain": p.auth_domain,
        "idp_provider": p.idp_provider,
        "idp_client_id": p.idp_client_id,
        "idp_url": p.idp_url,
        "cookie_expire": p.cookie_expire,
        "tls": p.tls,
        "acme_email": p.acme_email,
        "z2m_route": p.z2m_route,
        "z2m_domain": p.z2m_domain,
        "users": p.users,
    }


def render_renderer_inputs(p: Plan) -> None:
    """The renderer's base, and the directory the app writes its list in, owned by whoever runs
    setup so Docker does not create them as root."""
    _write(
        p.root / "data" / "pomerium-base" / pomerium.BASE_FILE,
        json.dumps(pomerium_base(p), indent=1) + "\n",
    )
    (p.root / "data" / "app" / "users").mkdir(parents=True, exist_ok=True)


def render_pomerium(p: Plan, sec: Path) -> None:
    out = p.root / "data" / "pomerium"
    shared = _b64secret(sec / "pomerium_shared_secret")
    cookie = _b64secret(sec / "pomerium_cookie_secret")
    env = [
        f"SHARED_SECRET={shared}",
        f"COOKIE_SECRET={cookie}",
        f"IDP_CLIENT_SECRET={p.idp_client_secret}",
    ]
    _write(sec / "pomerium.env", "\n".join(env) + "\n", 0o600)

    base = pomerium_base(p)
    try:
        listed = pomerium.read_list(p.root / "data" / "app" / "users" / pomerium.LIST_FILE)
    except pomerium.ListError as exc:
        print(f"• Pomerium's config left as it is: {exc}", file=sys.stderr)
    else:
        text = pomerium.config_text(base, listed)
        path = out / pomerium.CONFIG_FILE
        if not path.exists() or path.read_text() != text:
            out.mkdir(parents=True, exist_ok=True)
            pomerium.write_atomic(path, text)
    (out / "autocert").mkdir(parents=True, exist_ok=True)


def active_color(root: Path) -> str:
    """The color data/deploy/active_color names, defaulting to blue when absent or unrecognized."""
    f = root / "data" / "deploy" / "active_color"
    if f.exists():
        c = f.read_text().strip()
        if c in VALID_COLORS:
            return c
    return "blue"


def render_ingress(p: Plan) -> None:
    """Create data/deploy/active_color once (default blue; ./sensable rewrites it on cutover) and
    render the ingress nginx.conf from it (docs/specs/blue-green-standup.md)."""
    deploy = p.root / "data" / "deploy"
    deploy.mkdir(parents=True, exist_ok=True)
    marker = deploy / "active_color"
    if not marker.exists():
        pomerium.write_atomic(marker, "blue\n")
    template = (p.root / "deploy" / "ingress" / "nginx.conf.template").read_text()
    text = template.replace(INGRESS_COLOR_MARK, active_color(p.root))
    out = p.root / "data" / "ingress"
    conf = out / "nginx.conf"
    if not conf.exists() or conf.read_text() != text:
        out.mkdir(parents=True, exist_ok=True)
        pomerium.write_atomic(conf, text)


def _under(name: str, subtree: str) -> bool:
    """RFC 5280 dNSName constraint: the subtree itself and every name below it."""
    return name == subtree or name.endswith("." + subtree)


def render_local_ca(p: Plan) -> list[str]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    d = p.root / "data" / "certs"
    ca_key_f, ca_crt_f = p.root / "secrets" / "local-ca.key", d / "ca.crt"
    now = dt.datetime.now(dt.UTC)
    notes: list[str] = []
    names = sorted({n.lower() for n in (p.domain, p.auth_domain, p.z2m_domain, *p.extra_names)})
    # A new CA may sign for exactly the leaf's names and whatever lies under them.
    subtrees = [n for n in names if not any(m != n and _under(n, m) for m in names)]
    ca_key: Any = None
    ca_crt: Any = None
    replaced = ""
    if ca_key_f.exists() and ca_crt_f.exists():
        ca_key = serialization.load_pem_private_key(ca_key_f.read_bytes(), None)
        ca_crt = x509.load_pem_x509_certificate(ca_crt_f.read_bytes())
        try:  # CAs from early versions lack key identifiers, which strict verifiers reject
            ca_crt.extensions.get_extension_for_class(x509.SubjectKeyIdentifier)
        except x509.ExtensionNotFound:
            replaced = "replaced outdated local CA"
        else:
            nc = ca_crt.extensions.get_extension_for_class(x509.NameConstraints).value
            permitted = [s.value for s in nc.permitted_subtrees or []]
            uncovered = [n for n in names if not any(_under(n, s) for s in permitted)]
            if uncovered:
                replaced = f"replaced local CA, which did not cover {', '.join(uncovered)}"
        if replaced:
            ca_key = ca_crt = None
    if ca_key is None:
        ca_key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Sensable local development CA")])
        ca_crt = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=825))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    key_cert_sign=True,
                    crl_sign=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False
            )
            .add_extension(
                x509.NameConstraints(  # limits what a leaked key could impersonate
                    permitted_subtrees=[x509.DNSName(n) for n in subtrees], excluded_subtrees=None
                ),
                critical=True,
            )
            .sign(ca_key, hashes.SHA256())
        )
        _write(
            ca_key_f,
            ca_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
            0o600,
        )
        _write(ca_crt_f, ca_crt.public_bytes(serialization.Encoding.PEM))
        notes.append(
            f"{replaced}: trust the new data/certs/ca.crt again on each device, then run "
            "./sensable restart (see docs/local-tls.md)"
            if replaced
            else "created local CA data/certs/ca.crt: trust it once in your browser/phone "
            "(see docs/local-tls.md)"
        )
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, p.domain)]))
        .issuer_name(ca_crt.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=397))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        # Key identifiers are required by strict verifiers (e.g. Python 3.13's default context).
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    crt_f = d / "server.crt"
    if crt_f.exists():
        cur = x509.load_pem_x509_certificate(crt_f.read_bytes())
        san = cur.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        try:
            aki = cur.extensions.get_extension_for_class(x509.AuthorityKeyIdentifier).value
            ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
            same_ca = aki.key_identifier == ski.digest
        except x509.ExtensionNotFound:
            same_ca = False
        fresh = cur.not_valid_after_utc - now > dt.timedelta(days=30)
        if same_ca and fresh and sorted(san.get_values_for_type(x509.DNSName)) == names:
            return notes
    _write(crt_f, leaf.public_bytes(serialization.Encoding.PEM))
    _write(
        d / "server.key",
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        0o600,
    )
    notes.append(f"issued local certificate for {', '.join(names)}")
    return notes


def render_app(p: Plan, sec: Path) -> None:
    from .push import generate_vapid_pem

    vapid = sec / "vapid_private.pem"
    if not vapid.exists():
        _write(vapid, generate_vapid_pem(), 0o600)
        print("generated secrets/vapid_private.pem")
    (p.root / "data" / "app").mkdir(parents=True, exist_ok=True)
    (p.root / "data" / "certs").mkdir(parents=True, exist_ok=True)
    public = f"https://{p.domain}"
    env = {
        "SENSABLE_PUBLIC_URL": public,
        "SENSABLE_AUTH_VERIFIER": p.verifier,
        "SENSABLE_MQTT_BASE_TOPIC": p.base_topic,
        "SENSABLE_VAPID_SUBJECT": f"mailto:{p.acme_email}" if p.acme_email else public,
        "SENSABLE_INPUTS_SHA256": _inputs_sha256(p.root, APP_INPUTS),
    }
    if p.verifier == "pomerium":
        # Fetched inside Docker via the proxy's network alias (see compose.yaml).
        scheme = "http" if p.tls in PLAIN_HTTP_MODES else "https"
        env["SENSABLE_AUTH_JWKS_URL"] = f"{scheme}://{p.domain}/.well-known/pomerium/jwks.json"
        env["SENSABLE_AUTH_AUDIENCE"] = p.domain
        env["SENSABLE_AUTH_ISSUER"] = p.domain
        if p.tls == "local":
            env["SENSABLE_AUTH_JWKS_CA_FILE"] = "/certs/ca.crt"
    if p.timescale:
        pw = _secret(sec / "postgres_password.txt")
        env["SENSABLE_DATABASE_URL"] = (
            f"postgresql+asyncpg://{p.postgres_user}:{pw}@timescale:5432/{p.postgres_db}"
        )
        (p.root / "data" / "postgres").mkdir(parents=True, exist_ok=True)
    else:
        env["SENSABLE_DATABASE_URL"] = "sqlite+aiosqlite:////data/sensable.db"
    for name in ("mqtt_simulator.txt", "postgres_password.txt"):
        # Compose requires every declared secret file to exist; unused ones stay empty.
        if not (sec / name).exists():
            _write(sec / name, "", 0o600)
    body = "# Generated by `sensable setup`. Do not edit; change .env and re-run setup.\n"
    body += "".join(f"{k}={v}\n" for k, v in env.items())
    # Single quotes: Compose reads the value literally, with no $ expansion or # comment.
    body += "".join(f"{k}='{v}'\n" for k, v in p.app_settings.items())
    _write(p.root / "data" / "app.env", body, 0o600)


def run(root: Path) -> int:
    try:
        plan = build_plan(root)
    except SetupError as exc:
        print(f"setup failed: {exc}", file=sys.stderr)
        return 2
    sec = root / "secrets"
    sec.mkdir(mode=0o700, exist_ok=True)
    os.chmod(sec, stat.S_IRWXU)
    notes: list[str] = []
    render_mosquitto(plan, sec)
    notes += render_z2m(plan, sec)
    render_renderer_inputs(plan)
    render_ingress(plan)
    if plan.verifier == "pomerium":
        render_pomerium(plan, sec)
    if plan.tls == "local":
        notes += render_local_ca(plan)
    render_app(plan, sec)
    for n in notes:
        print(f"• {n}")
    print(
        f"setup ok: https://{plan.domain} (tls={plan.tls}, "
        f"auth={plan.verifier}/{plan.idp_provider}, simulator={'on' if plan.simulator else 'off'})"
    )
    return 0
