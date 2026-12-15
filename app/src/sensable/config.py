# SPDX-License-Identifier: Apache-2.0
"""Configuration.

Two sources, per 12-Factor:
- ``Settings``: deployment values and secret *file paths* from ``SENSABLE_*`` environment variables.
- ``SiteConfig``: the single commented YAML file (users, locations, devices, alert rules).
"""

from __future__ import annotations

import ipaddress
import re
from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    PlainSerializer,
    StrictFloat,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from .designations.kind import from_context as types_from_context
from .designations.kind import validate as validate_designation
from .slug import slug
from .text import clean_text

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|m|h|d)\s*$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(value: Any) -> timedelta:
    """Accept ``30s``, ``10m``, ``2h``, ``1d``, a number of seconds, or a timedelta."""
    if isinstance(value, timedelta):
        return value
    if isinstance(value, int | float):
        return timedelta(seconds=value)
    if isinstance(value, str):
        m = _DURATION_RE.match(value)
        if m:
            try:
                return timedelta(seconds=float(m.group(1)) * _UNITS[m.group(2)])
            except OverflowError:
                pass  # too long for a timedelta: refused below like any other bad duration
    raise ValueError(f"invalid duration {value!r}; use e.g. 30s, 10m, 2h, 1d")


def fmt_duration(td: timedelta) -> str:
    secs = int(td.total_seconds())
    for unit in ("d", "h", "m"):
        if secs and secs % _UNITS[unit] == 0:
            return f"{secs // _UNITS[unit]}{unit}"
    return f"{secs}s"


Duration = Annotated[
    timedelta,
    BeforeValidator(parse_duration),
    PlainSerializer(fmt_duration, return_type=str),
    Field(json_schema_extra={"type": "string", "pattern": _DURATION_RE.pattern}),
]

_ID_RE = r"^[a-z0-9][a-z0-9_-]{0,62}$"


class Role(StrEnum):
    viewer = "viewer"
    operator = "operator"  # may control devices and change their settings (features.control)
    admin = "admin"  # may view raw messages and admin-only routes


ROLE_RANK = {Role.viewer: 0, Role.operator: 1, Role.admin: 2}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# docs/specs/scheduled-events.md, Behavior 1: numbers only, never a boolean or a string.
Latitude = Annotated[StrictFloat, Field(ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[StrictFloat, Field(ge=-180, le=180, allow_inf_nan=False)]


def check_timezone(v: str) -> str:
    """``UTC``, or a zone name with a ``/`` that loads, outside the ``posix/`` and ``right/``
    trees: the names a browser can format (docs/specs/site-area.md)."""
    ok = v == "UTC" or ("/" in v and not v.startswith(("posix/", "right/")))
    if ok:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            ok = False
    if not ok:
        raise ValueError(f"unknown timezone {v!r}; use UTC or a zone name like America/Chicago")
    return v


class Site(_Strict):
    name: str = Field(
        "Sensable",
        description="Shown in the UI title and notifications. Seeds a fresh install; once an "
        "admin moves the name, time zone and location into Sensable, the file no longer sets them.",
    )
    timezone: str = Field(
        "UTC",
        description="UTC, or an IANA zone name such as America/Chicago, for display. Storage and "
        "API are UTC. Seeds a fresh install, as the name does.",
    )
    latitude: Latitude | None = Field(
        None,
        description="Degrees north, -90 to 90; with longitude, for sunrise and sunset events. "
        "Both or neither. Seeds a fresh install, as the name does.",
    )
    longitude: Longitude | None = Field(
        None, description="Degrees east, -180 to 180; with latitude. Both or neither."
    )

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str) -> str:
        return check_timezone(v)

    @model_validator(mode="after")
    def _both_or_neither(self) -> Site:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("site: latitude and longitude are set together or not at all")
        return self


class Units(_Strict):
    temperature: Literal["celsius", "fahrenheit"] = Field(
        "celsius",
        description="Default display unit. The API always uses SI/metric. Seeds a fresh "
        "install; once an admin moves the unit and retention into Sensable, the file no longer "
        "sets them.",
    )


class User(_Strict):
    email: EmailStr
    roles: list[Role] = Field(default_factory=lambda: [Role.viewer])

    @property
    def top_role(self) -> Role:
        return max(self.roles, key=lambda r: ROLE_RANK[r])


class Auth(_Strict):
    users: list[User] = Field(
        default_factory=list,
        description="Who may sign in, checked at the proxy and again in the app. Admins are always "
        "set here; viewers and operators only until an admin moves them into Sensable "
        "(docs/specs/users-in-zbui.md).",
    )

    @field_validator("users")
    @classmethod
    def _unique(cls, users: list[User]) -> list[User]:
        seen: set[str] = set()
        for u in users:
            key = u.email.lower()
            if key in seen:
                raise ValueError(f"duplicate user {u.email}")
            seen.add(key)
        return users


class Location(_Strict):
    id: str = Field(pattern=_ID_RE)
    name: str
    parent: str | None = Field(None, description="Optional parent location id.")


def _text(what: str) -> Any:
    """A validator for a name, label or title: trimmed, 1 to 60 characters, no control
    characters."""

    def check(v: str) -> str:
        return clean_text(v, what)

    return check


def _no_schema_default(schema: dict[str, Any]) -> None:
    """Keep a computed default out of the JSON Schema, where editors would offer it as a value."""
    schema.pop("default", None)


class Panel(_Strict):
    """A view shown on a location, or on the home page when ``location`` is None
    (docs/specs/home-panels.md). ``settings`` is validated with its kind's model
    (docs/specs/kind-add-ons.md, "Validation")."""

    kind: str = Field(description="One of the installed panel kinds.")
    id: str = Field(
        "panel",
        pattern=_ID_RE,
        description="Unique across the site. Default: a slug of the title, or `panel`.",
        json_schema_extra=_no_schema_default,
    )
    location: str | None = Field(
        pattern=_ID_RE,
        description="Id of the location it is shown on, or null for the top of the home page.",
    )
    title: str = Field(min_length=1, max_length=60, description="Heading.")
    settings: Any = Field(description="The kind's settings.")

    @model_validator(mode="before")
    @classmethod
    def _default_id(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("id") is None and isinstance(data.get("title"), str):
            return {**data, "id": slug(data["title"], "panel")}
        return data

    @field_validator("kind")
    @classmethod
    def _installed(cls, v: str, info: ValidationInfo) -> str:
        from .panels.kind import check_kind

        return check_kind(cls, v, info)

    @field_validator("settings")
    @classmethod
    def _settings(cls, v: Any, info: ValidationInfo) -> Any:
        from .panels.kind import check_settings

        return check_settings("Settings").__func__(cls, v, info)


class DeviceOverride(_Strict):
    location: str | None = None
    label: str | None = None
    hidden: bool = False
    stale_after: Duration | None = Field(None, description="Overrides alerts.defaults.stale_after.")
    designation: Any = Field(None, description="What the device supplies or measures; at most one.")

    @field_validator("designation")
    @classmethod
    def _designation(cls, v: Any, info: ValidationInfo) -> Any:
        return validate_designation(v, types_from_context(info), "Model", config=True)


class Match(_Strict):
    """Which devices a rule applies to. Empty means all devices."""

    device: str | None = Field(None, description="Device ID or friendly name.")
    location: str | None = None


BUILTIN_RULE_IDS = (
    "offline",
    "stale",
    "battery-low",
    "firmware-update",
    "automation-not-followed",
)


class ThresholdRule(_Strict):
    id: str | None = Field(
        None,
        pattern=_ID_RE,
        description="Defaults to a slug of name. The built-in rules hold `offline`, `stale`,"
        " `battery-low`, `firmware-update` and `automation-not-followed`.",
    )
    name: str
    match: Match = Field(default_factory=Match)
    property: str = Field(description="Any numeric property the device exposes.")
    above: float | None = None
    below: float | None = None
    hysteresis: float = Field(
        0.0, ge=0, description="Clears only after moving this far back past the threshold."
    )
    for_: Duration = Field(timedelta(0), alias="for", description="Must hold this long to fire.")
    repeat: Duration | None = Field(None, description="Re-notify interval while firing.")
    severity: Literal["info", "warning", "critical"] = "warning"

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _check(self) -> ThresholdRule:
        if (self.above is None) == (self.below is None):
            raise ValueError(f"rule {self.name!r}: set exactly one of 'above' or 'below'")
        if self.id is None:
            self.id = re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-")[:63] or "rule"
        return self


class AlertDefaults(_Strict):
    offline: bool = Field(True, description="Alert when its transport marks a device offline.")
    stale_after: Duration | None = Field(
        timedelta(hours=2), description="Alert when a device sends nothing for this long."
    )
    battery_low: float | None = Field(20, ge=0, le=100, description="Percent; null disables.")
    firmware_update: bool = Field(
        False, description="Alert when a device has a firmware update available."
    )
    repeat: Duration = Field(timedelta(hours=6), description="Default re-notify interval.")


class Alerts(_Strict):
    defaults: AlertDefaults = Field(default_factory=AlertDefaults)
    rules: list[ThresholdRule] = Field(default_factory=list)
    max_notifications_per_hour: int = Field(
        20, ge=1, description="Per-user cap; extra alerts are summarized."
    )

    @field_validator("rules")
    @classmethod
    def _check_ids(cls, rules: list[ThresholdRule]) -> list[ThresholdRule]:
        ids = [r.id or "" for r in rules]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(f"duplicate rule ids: {sorted(dup)}")
        taken = sorted(set(ids) & set(BUILTIN_RULE_IDS))
        if taken:
            raise ValueError(
                f"rule ids {taken} are reserved for the built-in rules"
                f" {list(BUILTIN_RULE_IDS)}; give the rule another id or name"
            )
        return rules


class Features(_Strict):
    control: bool = Field(
        False,
        description="Allow operators to send commands to writable devices and change the "
        "settings stored on devices (ADR-0010, ADR-0026).",
    )
    pairing: bool = Field(
        False,
        description="Allow admins to open permit join and remove devices from the UI (ADR-0015).",
    )
    firmware: bool = Field(
        False,
        description="Allow admins to check for and install firmware updates from the UI "
        "(ADR-0031).",
    )


class Retention(_Strict):
    """Seeds a fresh install; once an admin moves the unit and retention into Sensable, the file no
    longer sets them."""

    raw_messages: Duration = Field(timedelta(days=30), description="Raw JSON payloads.")
    readings: Duration = Field(timedelta(days=365), description="Full-resolution readings.")
    # Hourly rollups are kept indefinitely.


class SiteConfig(_Strict):
    """Root of ``config/sensable.yaml``."""

    version: Literal[1] = 1
    site: Site = Field(default_factory=Site)
    units: Units = Field(default_factory=Units)
    auth: Auth = Field(default_factory=Auth)
    locations: list[Location] = Field(default_factory=list)
    devices: dict[str, DeviceOverride] = Field(
        default_factory=dict, description="Keyed by device ID or the name its transport reports."
    )
    panels: list[Panel] = Field(
        default_factory=list,
        description="Views shown on locations, in this order within each location "
        "(docs/specs/location-panels.md).",
    )
    alerts: Alerts = Field(default_factory=Alerts)
    features: Features = Field(default_factory=Features)
    retention: Retention = Field(default_factory=Retention)
    app_name: str | None = Field(
        None,
        description="The app's own name, shown where the UI names the software; Sensable until set. "
        "Stored at start whenever it differs from the stored name; removing it keeps the stored "
        "name (docs/specs/app-name.md).",
    )

    @field_validator("app_name")
    @classmethod
    def _app_name(cls, v: str | None) -> str | None:
        return None if v is None else clean_text(v, "app_name")

    @field_validator("panels")
    @classmethod
    def _unique_panel_ids(cls, v: list[Panel]) -> list[Panel]:
        ids = [p.id for p in v]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"duplicate panel id(s): {', '.join(dup)}")
        return v

    @model_validator(mode="after")
    def _refs(self) -> SiteConfig:
        loc_ids = {loc.id for loc in self.locations}
        if len(loc_ids) != len(self.locations):
            raise ValueError("duplicate location ids")
        for loc in self.locations:
            if loc.parent and loc.parent not in loc_ids:
                raise ValueError(f"location {loc.id!r}: unknown parent {loc.parent!r}")
        for name, d in self.devices.items():
            if d.location and d.location not in loc_ids:
                raise ValueError(f"device {name!r}: unknown location {d.location!r}")
        for r in self.alerts.rules:
            if r.match.location and r.match.location not in loc_ids:
                raise ValueError(f"rule {r.id!r}: unknown location {r.match.location!r}")
        return self


def load_site_config(
    path: Path, kinds: list[Any] | None = None, types: list[Any] | None = None
) -> SiteConfig:
    """The site config, its panels and designations validated with ``kinds`` and ``types``
    (discovery's when None)."""
    if not path.exists():
        raise FileNotFoundError(
            f"config file {path} not found; copy config/sensable.example.yaml to config/sensable.yaml"
        )
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return SiteConfig.model_validate(data, context={"kinds": kinds, "types": types})


def site_config_schema(kinds: list[Any], types: list[Any]) -> dict[str, Any]:
    """The JSON Schema of ``config/sensable.yaml`` with these kinds' and types' models; a kinded
    type's are left out, since the file may not hold one (docs/specs/designation-kinds.md)."""
    from .kind_schemas import designation_place, panel_variants, put_models

    types = [t for t in types if not t.kinded]
    schema = SiteConfig.model_json_schema(by_alias=True)
    defs = schema["$defs"]
    put_models(defs, [k.Settings for k in kinds], "#/$defs/{model}", "validation")
    put_models(defs, [t.Model for t in types], "#/$defs/{model}", "validation")
    panel_variants(defs["Panel"], [(k.kind, f"#/$defs/{k.Settings.__name__}") for k in kinds])
    designation_place(
        defs["DeviceOverride"]["properties"], [f"#/$defs/{t.Model.__name__}" for t in types]
    )
    return schema


class Verifier(StrEnum):
    pomerium = "pomerium"
    jwt_header = "jwt-header"
    lan_only = "lan-only"


LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
# Asymmetric JWS algorithms: RFC 7518 sec. 3.1, and EdDSA (RFC 8037).
JWS_ALGORITHMS = (
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
)


class Settings(BaseSettings):
    """Environment (``SENSABLE_*``). Secrets are read from files, never from plain env values."""

    model_config = SettingsConfigDict(env_prefix="SENSABLE_", extra="ignore")

    config_file: Path = Path("/config/sensable.yaml")
    database_url: str = "sqlite+aiosqlite:////data/sensable.db"
    # The users list the Pomerium renderer reads, once users are managed in Sensable
    # (docs/specs/users-in-zbui.md); host data/app/users/.
    users_dir: Path = Path("/data/users")
    static_dir: Path | None = Path("/app/web")

    public_url: str = "https://sensable.localhost"

    # Blue/green standup (docs/specs/blue-green-standup.md). color is this container's immutable
    # color; with none set, blue/green is off and the app is always active. active_color_file is the
    # host-written file (mounted read-only) naming the color that should be active.
    color: str | None = None
    active_color_file: Path = Path("/deploy/active_color")
    role_poll_seconds: float = 1.0
    # How long a demotion waits for in-flight requests to finish against open storage before it
    # closes storage anyway. Bounded so the container settles parked well within the cutover's own
    # quiesce timeout (docs/specs/blue-green-standup.md).
    drain_grace_seconds: float = 10.0

    # The enabled transports, each a folder of sensable.transports (docs/specs/transports.md);
    # each reads its own settings from the environment.
    transports: list[str] = []

    # A device command is sent again this many seconds after a send no state has matched, up
    # to this many sends in all (docs/specs/command-tracking.md).
    command_resend_after: float = Field(default=15.0, gt=0)
    command_max_sends: int = Field(default=3, ge=1)
    # A remote settings request is resent at a report from the device once its last send is
    # this old, up to this many sends, and ends not confirmed after the limit, in seconds
    # (docs/specs/remote-settings.md).
    remote_resend_after: float = Field(default=60.0, gt=0)
    remote_max_sends: int = Field(default=10, ge=1)
    remote_limit: float = Field(default=86400.0, gt=0)

    auth_verifier: Verifier = Verifier.pomerium
    auth_jwks_url: str | None = (
        None  # default for pomerium: <public_url>/.well-known/pomerium/jwks.json
    )
    auth_jwks_ca_file: Path | None = None  # extra CA to trust when fetching JWKS (local CA)
    auth_audience: str | None = None  # default: host of public_url
    auth_issuer: str | None = None  # default for pomerium: host of public_url
    auth_jwt_header: str = "X-Pomerium-Jwt-Assertion"
    auth_email_claim: str = "email"
    auth_algorithms: list[str] = ["ES256", "RS256"]
    auth_lan_cidrs: list[str] = [
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "::1/128",
        "fc00::/7",
    ]
    auth_lan_email: str = "admin@lan.invalid"

    vapid_private_key_file: Path | None = None
    vapid_subject: str | None = None  # mailto: or https: contact (RFC 8292 sec. 2.1)

    log_level: str = "INFO"
    metrics_enabled: bool = False
    api_docs_enabled: bool = False  # Swagger UI at /api/v1/docs; development only

    @field_validator("log_level")
    @classmethod
    def _known_level(cls, v: str) -> str:
        if v.upper() not in LOG_LEVELS:
            raise ValueError(f"must be one of {', '.join(LOG_LEVELS)}")
        return v

    @field_validator("auth_algorithms")
    @classmethod
    def _asymmetric(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("needs at least one algorithm")
        if bad := [a for a in v if a not in JWS_ALGORITHMS]:
            raise ValueError(f"{', '.join(bad)} not allowed; use {', '.join(JWS_ALGORITHMS)}")
        return v

    @field_validator("auth_lan_cidrs")
    @classmethod
    def _private_networks(cls, v: list[str]) -> list[str]:
        # lan-only trusts every address in these networks as admin, with no login.
        if not v:
            raise ValueError("needs at least one network")
        for c in v:
            if not ipaddress.ip_network(c).is_private:
                raise ValueError(f"{c} is not a private network")
        return v

    @property
    def public_host(self) -> str:
        return urlparse(self.public_url).hostname or "localhost"

    @property
    def public_origin(self) -> str:
        u = urlparse(self.public_url)
        return f"{u.scheme}://{u.netloc}"
