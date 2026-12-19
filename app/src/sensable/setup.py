# SPDX-License-Identifier: Apache-2.0
"""``sensable setup``: idempotent bootstrap.

Reads ``.env`` and ``config/sensable.yaml``, validates them, generates any missing secrets, and
renders the Mosquitto and Pomerium configs under ``data/``, and each enabled transport's part
(docs/specs/transports.md, Phase 2c). Safe to re-run: existing secrets are never regenerated.
``--check`` runs every validation and writes nothing.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from pydantic import ValidationError
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from . import pomerium
from .config import Settings, load_site_config
from .deploy import VALID_COLORS

ADAPTERS = {"ember", "zstack", "deconz", "zigate", "zboss", "ezsp", "zoh"}
INGRESS_COLOR_MARK = "@@COLOR@@"

if TYPE_CHECKING:
    from .transports import SetupPart, Transport

IDPS = {"google", "github", "azure", "okta", "auth0", "cognito", "gitlab", "apple", "oidc"}
TLS_MODES = {"acme", "local", "tunnel", "proxy"}
PLAIN_HTTP_MODES = {"tunnel", "proxy"}  # TLS ends in front of Pomerium
# The app's Mosquitto password, shared by the transports that use the bundled broker.
APP_PASSWORD = Path("transports") / "mosquitto.txt"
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
    "SENSABLE_AUTH_LAN_EMAIL": "lan-only",
}
LIST_SETTINGS = {"SENSABLE_AUTH_ALGORITHMS", "SENSABLE_TRANSPORTS"}
# The .env keys besides PASS_THROUGH and the transports' own: setup's, and those Compose or
# ./sensable read.
CORE_KEYS = frozenset(
    "SENSABLE_" + k
    for k in (
        "AUTH_VERIFIER",
        "TLS",
        "DOMAIN",
        "AUTH_DOMAIN",
        "ACME_EMAIL",
        "IDP_PROVIDER",
        "IDP_CLIENT_ID",
        "IDP_CLIENT_SECRET",
        "IDP_PROVIDER_URL",
        "CLOUDFLARE_TUNNEL_TOKEN",
        "SESSION_LIFETIME",
        "LOCAL_CERT_EXTRA_NAMES",
        "POSTGRES_USER",
        "POSTGRES_DB",
        "UID",
        "GID",
        "IMAGE",
        "VERSION",
        "VERSION_BLUE",
        "VERSION_GREEN",
        "BUILD_REF",
        "REVISION",
        "HTTP_BIND",
        "HTTP_PORT",
        "HTTPS_BIND",
        "HTTPS_PORT",
        "PROXY_NETWORK",
        "SIM_DEVICES",
        "SIM_SPEED",
        # The blue/green cutover's knobs, read only by ./sensable: its timing (blue-green-standup.md)
        # and its backup before a migration (cutover-backup.md).
        "CUTOVER_BACKUP",
        "CUTOVER_TIMEOUT",
        "POLL_INTERVAL",
        "QUIESCE_TIMEOUT",
    )
)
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


def known_keys(transports: list[Transport]) -> frozenset[str]:
    """Every ``SENSABLE_*`` key ``.env`` may set, given the installed transports."""
    keys = set(CORE_KEYS) | set(PASS_THROUGH)
    for t in transports:
        if t.setup is not None:
            keys |= t.setup.keys
    return frozenset(keys)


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
class TransportEnv:
    """What a transport's setup hook reads: ``.env`` as setup reads it, limited to its keys."""

    env: Env
    keys: frozenset[str]
    root: Path
    domain: str
    simulator: bool

    def get(self, key: str, default: str | None = None) -> str:
        if key not in self.keys:
            raise KeyError(f"{key} is not one of the transport's setup keys")
        return self.env.get(key, default)

    def flag(self, key: str, default: bool = False) -> bool:
        return self.get(key, str(default)).strip().lower() in {"1", "true", "yes", "on"}

    def error(self, message: str) -> None:
        self.env.errors.append(message)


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
    simulator: bool
    timescale: bool
    postgres_user: str
    postgres_db: str
    cookie_expire: str
    users: list[dict[str, Any]]
    tunnel_token: str = ""
    extra_names: list[str] = field(default_factory=list)
    app_settings: dict[str, str] = field(default_factory=dict)  # written as-is to data/app.env
    parts: list[SetupPart] = field(default_factory=list)  # the enabled transports'


def build_plan(root: Path, transports: list[Transport]) -> Plan:
    env = Env(parse_env(root / ".env"))
    known = known_keys(transports)
    # .env alone: a key set in the process environment is not the operator's site setting.
    for key in env.raw:
        if key.startswith("SENSABLE_") and key not in known:
            env.errors.append(f"{key} is not a setting")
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
    profiles = {p.strip() for p in env.get("COMPOSE_PROFILES", "").split(",") if p.strip()}
    if tls == "tunnel":
        env.get("SENSABLE_CLOUDFLARE_TUNNEL_TOKEN", required=True)
    # .env alone, not the process environment: ./sensable hands Compose the COMPOSE_FILE from .env.
    compose_files = {Path(f).name for f in env.raw.get("COMPOSE_FILE", "").split(":")}
    overlay = "compose.proxy.yaml" in compose_files
    if verifier == "lan-only":
        _refuse_lan_only_beyond_its_bind(env, tls, profiles, overlay)
    if tls == "proxy" and not overlay:
        # Without the overlay, Compose publishes the plain-HTTP listener on 0.0.0.0:80.
        env.errors.append(
            "SENSABLE_TLS=proxy needs COMPOSE_FILE=compose.yaml:compose.proxy.yaml in .env"
        )
    app_settings = _app_settings(env, verifier)
    parts = _transport_parts(env, transports, root, domain, profiles, compose_files)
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
        simulator="dev" in profiles,
        timescale="timescale" in profiles,
        postgres_user=env.get("SENSABLE_POSTGRES_USER", "sensable"),
        postgres_db=env.get("SENSABLE_POSTGRES_DB", "sensable"),
        cookie_expire=env.get("SENSABLE_SESSION_LIFETIME", "720h"),
        tunnel_token=env.get("SENSABLE_CLOUDFLARE_TUNNEL_TOKEN") if tls == "tunnel" else "",
        users=[{"email": u.email.lower(), "role": u.top_role.value} for u in cfg.auth.users],
        extra_names=[
            n.strip().lower()
            for n in env.get("SENSABLE_LOCAL_CERT_EXTRA_NAMES").split(",")
            if n.strip()
        ],
        app_settings=app_settings,
        parts=parts,
    )


def _transport_parts(
    env: Env,
    transports: list[Transport],
    root: Path,
    domain: str,
    profiles: set[str],
    compose_files: set[str],
) -> list[SetupPart]:
    """Each enabled transport's part, its app keys checked as the app will check them; problems
    go to ``env.errors``."""
    by_kind = {t.kind: t for t in transports}
    enabled = [k.strip() for k in env.get("SENSABLE_TRANSPORTS").split(",") if k.strip()]
    for kind in enabled:
        if kind not in by_kind:
            env.errors.append(f"SENSABLE_TRANSPORTS names {kind}, which is not installed")
    for t in transports:
        if t.setup is not None and t.setup.profile in profiles and t.kind not in enabled:
            env.errors.append(
                f"COMPOSE_PROFILES has the profile {t.setup.profile}, which runs the transport "
                f"{t.kind}, but SENSABLE_TRANSPORTS does not enable the transport {t.kind}"
            )
        if t.setup is not None and t.setup.overlay in compose_files and t.kind not in enabled:
            env.errors.append(
                f"COMPOSE_FILE loads {t.setup.overlay}, the overlay of the transport {t.kind}, "
                f"but SENSABLE_TRANSPORTS does not enable the transport {t.kind}"
            )
    parts: list[SetupPart] = []
    for kind in enabled:
        plugin = by_kind.get(kind)
        if plugin is None or plugin.setup is None:
            continue
        simulator = "dev" in profiles
        part = plugin.setup.plan(TransportEnv(env, plugin.setup.keys, root, domain, simulator))
        for key, value in part.app_env.items():
            if "'" in value or value.endswith("\\"):
                env.errors.append(f"{key} may not contain ' or end in \\")
        _check_model(plugin.settings_model, part.app_env, env.errors)
        parts.append(part)
    return parts


def _check_model(model: type[BaseSettings], values: dict[str, str], errors: list[str]) -> None:
    """Build a transport's settings model from ``values`` alone, as the app will from them."""
    prefix = model.model_config.get("env_prefix") or ""

    class Checked(model):  # type: ignore[valid-type,misc]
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

    try:
        Checked(**{k.removeprefix(prefix).lower(): v for k, v in values.items()})
    except ValidationError as exc:
        for e in exc.errors():
            errors.append(f"{prefix}{str(e['loc'][0]).upper()}: {e['msg']}")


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


def _refuse_lan_only_beyond_its_bind(env: Env, tls: str, profiles: set[str], overlay: bool) -> None:
    """lan-only has no sign-in, so whoever reaches the published ports is the admin: refuse
    anything that would carry it past the bind addresses (docs/specs/lan-only-stack.md)."""
    why = "lan-only has no sign-in"
    if tls != "local":
        env.errors.append(f"SENSABLE_TLS={tls} is for the Internet; lan-only needs local ({why})")
    for key in ("SENSABLE_HTTPS_BIND", "SENSABLE_HTTP_BIND"):
        value = env.get(key)
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:
            ip = None
        if ip is None or ip.is_unspecified or not ip.is_private:
            shown = value or "unset, which publishes on every address"
            env.errors.append(
                f"{key} must be a loopback or private address under lan-only, not {shown} ({why})"
            )
    if profiles & {"tunnel", "*"}:
        env.errors.append(
            f"COMPOSE_PROFILES starts cloudflared (tunnel), which would carry the Internet to "
            f"lan-only ({why})"
        )
    if overlay:
        env.errors.append(
            f"COMPOSE_FILE loads compose.proxy.yaml, which puts Pomerium behind another proxy; "
            f"lan-only cannot use it ({why})"
        )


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
        if env.get("SENSABLE_AUTH_JWT_HEADER").strip().lower() in ("", "x-pomerium-jwt-assertion"):
            env.errors.append(
                "SENSABLE_AUTH_JWT_HEADER must name your proxy's header for "
                "SENSABLE_AUTH_VERIFIER=jwt-header: Pomerium removes X-Pomerium-Jwt-Assertion"
            )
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
def write(path: Path, content: str | bytes, mode: int = 0o644) -> bool:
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
CLOUDFLARED_INPUTS = ("secrets/cloudflare_tunnel_token.txt",)
# Pomerium's secrets, as compose.yaml mounts them (docs/specs/secrets-as-files.md).
POMERIUM_SECRETS = (
    "pomerium_shared_secret",
    "pomerium_cookie_secret",
    "pomerium_idp_client_secret",
)
POMERIUM_INPUTS = tuple(f"secrets/{name}" for name in POMERIUM_SECRETS)


def _inputs_sha256(root: Path, rels: tuple[str, ...]) -> str:
    h = hashlib.sha256()
    for rel in rels:
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    return h.hexdigest()


def secret(path: Path, nbytes: int = 32) -> str:
    """Return the secret in ``path``, generating it once. Never overwrites a non-empty file."""
    if path.exists() and path.read_text().strip():
        return path.read_text().strip()
    value = secrets.token_urlsafe(nbytes)
    write(path, value + "\n", 0o600)
    secrets_dir = next(a for a in path.parents if a.name == "secrets")
    print(f"generated {path.relative_to(secrets_dir.parent)}")
    return value


def _b64secret(path: Path) -> None:
    """32 random bytes, base64 (Pomerium's format for shared_secret / cookie_secret), generated
    once into ``path`` when it is missing or empty. Written with no trailing newline, which
    Pomerium refuses in a secret file."""
    value = path.read_text().strip() if path.exists() else ""
    if not value:
        value = base64.b64encode(secrets.token_bytes(32)).decode()
        print(f"generated {path.relative_to(path.parents[1])}")
    write(path, value, 0o600)


# ---------------------------------------------------------------- renderers
def render_mosquitto(p: Plan, sec: Path) -> None:
    out = p.root / "data" / "mosquitto" / "config"
    own = [u for part in p.parts for u in part.users]
    users = [*own, "sensable", "healthcheck", *(["simulator"] if p.simulator else [])]
    files = {u: sec / (APP_PASSWORD if u == "sensable" else Path(f"mqtt_{u}.txt")) for u in users}
    lines = [f"{u}:{mosquitto_hash(secret(files[u]))}" for u in users]
    # Hashes are salted, so only rewrite when the set of users changed (keeps setup idempotent).
    passwd = out / "passwd"
    current = (
        {ln.split(":", 1)[0] for ln in passwd.read_text().splitlines()}
        if passwd.exists()
        else set()
    )
    if current != set(users) or _stale(passwd, list(files.values())):
        write(passwd, "\n".join(lines) + "\n", 0o600)
    topics: dict[str, list[str]] = {u: [] for u in users}
    for part in p.parts:
        for user, rules in part.acl.items():
            topics[user] += rules
    topics["healthcheck"].append("topic read $SYS/broker/uptime")
    if p.simulator:
        topics["simulator"].append("topic readwrite sensable-sim/#")
    acl = ["# Generated by `sensable setup`. Edit the template logic, not this file."]
    for user in users:
        if topics[user]:
            acl += [f"user {user}", *topics[user], ""]
    write(out / "acl", "\n".join(acl), 0o600)
    write(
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


def pomerium_base(p: Plan) -> dict[str, Any]:
    """What the Pomerium renderer builds the config from: no secret (docs/specs/users-in-zbui.md,
    Behavior 11)."""
    routes = [
        {"host": r.host, "to": r.to, "websockets": r.websockets}
        for part in p.parts
        for r in part.routes
    ]
    if p.verifier == "lan-only":
        return {"verifier": p.verifier, "domain": p.domain, "tls": p.tls, "routes": routes}
    if p.verifier == "jwt-header":
        return {
            "verifier": p.verifier,
            "domain": p.domain,
            "tls": p.tls,
            "acme_email": p.acme_email,
        }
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
        "routes": routes,
        "users": p.users,
    }


def render_renderer_inputs(p: Plan) -> None:
    """The renderer's base, and the directory the app writes its list in, owned by whoever runs
    setup so Docker does not create them as root."""
    write(
        p.root / "data" / "pomerium-base" / pomerium.BASE_FILE,
        json.dumps(pomerium_base(p), indent=1) + "\n",
    )
    (p.root / "data" / "app" / "users").mkdir(parents=True, exist_ok=True)


def render_pomerium_secrets(p: Plan, sec: Path) -> None:
    """Pomerium's secrets as files, in every mode since Compose needs each declared secret file,
    and their hash in Pomerium's env_file, so a new one recreates it: `up -d` sees an env_file's
    content but not a secret file's (docs/specs/secrets-as-files.md)."""
    for name in POMERIUM_SECRETS[:2]:
        _b64secret(sec / name)
    idp = p.idp_client_secret if p.verifier == "pomerium" else ""
    write(sec / "pomerium_idp_client_secret", idp, 0o600)
    (sec / "pomerium.env").unlink(missing_ok=True)
    write(
        p.root / "data" / "pomerium.env",
        "# Generated by `sensable setup`. Do not edit.\n"
        f"SENSABLE_INPUTS_SHA256={_inputs_sha256(p.root, POMERIUM_INPUTS)}\n",
        0o600,
    )


def render_pomerium(p: Plan) -> None:
    out = p.root / "data" / "pomerium"
    base = pomerium_base(p)
    try:
        listed = (
            pomerium.read_list(p.root / "data" / "app" / "users" / pomerium.LIST_FILE)
            if p.verifier == "pomerium"
            else None
        )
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
    own = [n for part in p.parts for n in part.names]
    names = sorted({n.lower() for n in (p.domain, p.auth_domain, *own, *p.extra_names)})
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
        write(
            ca_key_f,
            ca_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
            0o600,
        )
        write(ca_crt_f, ca_crt.public_bytes(serialization.Encoding.PEM))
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
    write(crt_f, leaf.public_bytes(serialization.Encoding.PEM))
    write(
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


def _private_env(env: Path, *, check: bool) -> None:
    """.env holds secrets: setup makes it 0600, and --check, which writes nothing, says so."""
    if not env.exists():
        return
    mode = env.stat().st_mode & 0o777
    if not mode & 0o077:
        return
    if check:
        print(f"warning: .env is {mode:04o} and holds secrets; run chmod 600 .env", file=sys.stderr)
        return
    os.chmod(env, 0o600)
    print("tightened .env to 0600: it holds secrets")


def render_cloudflared(p: Plan, sec: Path) -> None:
    """The tunnel token as a file, empty outside tunnel mode, and its hash in cloudflared's
    env_file, so a new token recreates it: `up -d` sees an env_file's content but not a secret
    file's."""
    write(sec / "cloudflare_tunnel_token.txt", p.tunnel_token, 0o600)
    write(
        p.root / "data" / "cloudflared.env",
        "# Generated by `sensable setup`. Do not edit.\n"
        f"SENSABLE_INPUTS_SHA256={_inputs_sha256(p.root, CLOUDFLARED_INPUTS)}\n",
        0o600,
    )


def _pgpass_field(value: str) -> str:
    """``value`` as one field of a PostgreSQL password file, where `\\` and `:` are escaped."""
    return value.replace("\\", "\\\\").replace(":", "\\:")


def render_app(p: Plan, sec: Path) -> None:
    from .push import generate_vapid_pem

    vapid = sec / "vapid_private.pem"
    if not vapid.exists():
        write(vapid, generate_vapid_pem(), 0o600)
        print("generated secrets/vapid_private.pem")
    (p.root / "data" / "app").mkdir(parents=True, exist_ok=True)
    (p.root / "data" / "certs").mkdir(parents=True, exist_ok=True)
    public = f"https://{p.domain}"
    env = {
        "SENSABLE_PUBLIC_URL": public,
        "SENSABLE_AUTH_VERIFIER": p.verifier,
        "SENSABLE_VAPID_SUBJECT": f"mailto:{p.acme_email}" if p.acme_email else public,
        "SENSABLE_INPUTS_SHA256": _inputs_sha256(p.root, APP_INPUTS),
    }
    if p.verifier == "pomerium":
        # Fetched inside Docker: in plain-HTTP modes by the service's name, which public DNS
        # does not answer for, so with Pomerium gone the request does not go out to the
        # domain's public address in the clear; otherwise by the proxy's network alias (see
        # compose.yaml) over TLS.
        host = "http://pomerium" if p.tls in PLAIN_HTTP_MODES else f"https://{p.domain}"
        env["SENSABLE_AUTH_JWKS_URL"] = f"{host}/.well-known/pomerium/jwks.json"
        env["SENSABLE_AUTH_AUDIENCE"] = p.domain
        env["SENSABLE_AUTH_ISSUER"] = p.domain
        if p.tls == "local":
            env["SENSABLE_AUTH_JWKS_CA_FILE"] = "/certs/ca.crt"
    if p.timescale:
        pw = secret(sec / "postgres_password.txt")
        # The password reaches the app only through the file PGPASSFILE names in compose.yaml.
        env["SENSABLE_DATABASE_URL"] = (
            f"postgresql+asyncpg://{p.postgres_user}@timescale:5432/{p.postgres_db}"
        )
        fields = ("timescale", "5432", p.postgres_db, p.postgres_user, pw)
        write(sec / "pgpass", ":".join(map(_pgpass_field, fields)) + "\n", 0o600)
        (p.root / "data" / "postgres").mkdir(parents=True, exist_ok=True)
    else:
        env["SENSABLE_DATABASE_URL"] = "sqlite+aiosqlite:////data/sensable.db"
        write(sec / "pgpass", "", 0o600)
    for name in ("mqtt_simulator.txt", "postgres_password.txt"):
        # Compose requires every declared secret file to exist; unused ones stay empty.
        if not (sec / name).exists():
            write(sec / name, "", 0o600)
    body = "# Generated by `sensable setup`. Do not edit; change .env and re-run setup.\n"
    body += "".join(f"{k}={v}\n" for k, v in env.items())
    # Single quotes: Compose reads the value literally, with no $ expansion or # comment.
    body += "".join(f"{k}='{v}'\n" for k, v in p.app_settings.items())
    body += "".join(f"{k}='{v}'\n" for part in p.parts for k, v in part.app_env.items())
    write(p.root / "data" / "app.env", body, 0o600)


def run(root: Path, *, transports: list[Transport] | None = None, check: bool = False) -> int:
    """Set up ``root``, or with ``check`` validate it and write nothing. ``transports`` defaults
    to the installed ones."""
    if transports is None:
        from .transports import installed

        transports = installed()
    _private_env(root / ".env", check=check)
    try:
        plan = build_plan(root, transports)
    except SetupError as exc:
        print(f"{'check' if check else 'setup'} failed: {exc}", file=sys.stderr)
        return 2
    if check:
        print(f"check ok: https://{plan.domain}")
        return 0
    sec = root / "secrets"
    sec.mkdir(mode=0o700, exist_ok=True)
    os.chmod(sec, stat.S_IRWXU)
    (sec / APP_PASSWORD).parent.mkdir(mode=0o700, exist_ok=True)
    notes: list[str] = []
    render_mosquitto(plan, sec)
    for part in plan.parts:
        notes += part.render(sec)
    render_renderer_inputs(plan)
    render_ingress(plan)
    render_pomerium_secrets(plan, sec)
    render_pomerium(plan)
    if plan.tls == "local":
        notes += render_local_ca(plan)
    render_cloudflared(plan, sec)
    render_app(plan, sec)
    for n in notes:
        print(f"• {n}")
    print(
        f"setup ok: https://{plan.domain} (tls={plan.tls}, "
        f"auth={plan.verifier}{'/' + plan.idp_provider if plan.verifier == 'pomerium' else ''}, "
        f"simulator={'on' if plan.simulator else 'off'})"
    )
    return 0
