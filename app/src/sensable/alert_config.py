# SPDX-License-Identifier: Apache-2.0
"""The `alerts` area: rules, the built-in alerts' settings, the default repeat and the
notification cap (docs/specs/alerts-switch.md), and each device's own alert settings
(docs/specs/alerts-per-device.md).

``AlertConfig`` answers what is in force: the `alerts` section of ``config/sensable.yaml`` until an
admin switches the area into Sensable's database, then the database. ``AlertConfigAdmin`` is the
switch and every change after it; each change is committed, then loaded into ``AlertConfig``,
and the alert engine re-evaluates active alerts against it.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import math
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from .config import BUILTIN_RULE_IDS, SiteConfig, ThresholdRule, fmt_duration, parse_duration
from .layout import new_id
from .text import CONTROL, MAX_TEXT, clean_text, trim

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .layout import Layout, Locations
    from .registry import Device, Registry
    from .storage.repo import Audit, Storage

log = logging.getLogger(__name__)

SEVERITIES: tuple[str, ...] = ("info", "warning", "critical")
RANK = {s: i for i, s in enumerate(SEVERITIES)}
Severity = Literal["info", "warning", "critical"]
MIN_DURATION = timedelta(minutes=1)
MAX_DURATION = timedelta(days=365)
MAX_RULES = 200
MAX_CAP = 1000
MAX_PROPERTY = 64
MAX_DEVICE = 64
SWITCH_FIRST = "alerts come from config/sensable.yaml; switch with POST /api/v1/alerts/import first"


class AlertConfigError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


# ---------------------------------------------------------------- field types
def _number(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise ValueError("must be a number")
    if not math.isfinite(v):
        raise ValueError("must be finite")
    return float(v)


Number = Annotated[float, BeforeValidator(_number)]


def _duration(v: Any, *, zero: bool = False) -> timedelta:
    try:
        td = parse_duration(v)
    except (ValueError, OverflowError) as exc:
        raise ValueError(str(exc)) from None
    if td.microseconds:
        raise ValueError("must be a whole number of seconds")
    if zero and td == timedelta(0):
        return td
    if not MIN_DURATION <= td <= MAX_DURATION:
        raise ValueError("must be from 1 minute to 365 days" + (", or 0" if zero else ""))
    return td


def _span(v: Any) -> timedelta:
    return _duration(v)


def _hold(v: Any) -> timedelta:
    return _duration(v, zero=True)


Span = Annotated[
    timedelta,
    BeforeValidator(_span),
    PlainSerializer(fmt_duration, return_type=str),
    Field(json_schema_extra={"type": "string"}),
]
Hold = Annotated[
    timedelta,
    BeforeValidator(_hold),
    PlainSerializer(fmt_duration, return_type=str),
    Field(json_schema_extra={"type": "string"}),
]


def _plain(v: str, what: str, most: int) -> str:
    if not 1 <= len(v) <= most:
        raise ValueError(f"{what} must be 1 to {most} characters")
    if CONTROL.search(v):
        raise ValueError(f"{what} must not contain control characters")
    return v


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


Percent = Annotated[float, BeforeValidator(_number), Field(ge=1, le=99)]


# ---------------------------------------------------------------- rules
class Level(_Model):
    on: StrictBool
    value: Number | None = None


class Levels(_Model):
    info: Level
    warning: Level
    critical: Level

    def on(self) -> list[tuple[str, float]]:
        """The levels that are on, from info to critical, with their values."""
        out = []
        for sev in SEVERITIES:
            lv: Level = getattr(self, sev)
            if lv.on and lv.value is not None:
                out.append((sev, lv.value))
        return out


class RuleSpec(_Model):
    """A rule as an admin writes it."""

    name: str
    device: str | None = Field(description="A device id; null matches every device.")
    location: str | None = Field(description="A location id; null matches every location.")
    property: str
    direction: Literal["above", "below"]
    levels: Levels
    hysteresis: Number = Field(ge=0)
    hold: Hold = Field(description="How long a breach must last to fire; 0 fires at once.")
    repeat: Span | None = Field(description="Reminder interval; null uses the default repeat.")

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return clean_text(v, "name")

    @field_validator("property")
    @classmethod
    def _property(cls, v: str) -> str:
        return _plain(v, "property", MAX_PROPERTY)

    @field_validator("device", "location")
    @classmethod
    def _ref(cls, v: str | None) -> str | None:
        return None if v is None else _plain(v, "device or location", MAX_DEVICE)

    @model_validator(mode="after")
    def _levels(self) -> RuleSpec:
        _values_given(self.levels)
        check_order(self.levels, self.direction)
        return self


def _values_given(levels: Levels) -> None:
    for sev in SEVERITIES:
        lv: Level = getattr(levels, sev)
        if lv.on and lv.value is None:
            raise ValueError(f"level {sev} is on, so it needs a value")


def check_order(levels: Levels, direction: str) -> None:
    """Refuse levels that are on but not strictly ordered for ``direction``."""
    on = [v for _, v in levels.on()]
    rising = direction == "above"
    for a, b in itertools.pairwise(on):
        if (b <= a) if rising else (b >= a):
            order = "rise" if rising else "fall"
            raise ValueError(f"the levels that are on must {order} from info to critical")


class Rule(RuleSpec):
    id: str


# ---------------------------------------------------------------- built-in alerts
class Offline(_Model):
    on: StrictBool
    severity: Severity


class Stale(_Model):
    on: StrictBool
    severity: Severity
    after: Span | None = Field(
        description="The default stale-after; null: only devices with their own raise it."
    )


class Battery(_Model):
    on: StrictBool
    severity: Severity
    percent: Number = Field(ge=1, le=99)
    hysteresis: Number = Field(ge=0)
    repeat: Span | None


class FirmwareUpdate(_Model):
    on: StrictBool
    severity: Severity


FIRMWARE_DEFAULT = FirmwareUpdate.model_construct(on=False, severity="info")


class NotFollowed(_Model):
    """`automation-not-followed`'s settings, stored apart from `AlertSettings` so that a
    color without them still reads those (docs/specs/automation-not-followed.md, Behavior 2)."""

    on: StrictBool
    severity: Severity
    after: Span = Field(description="How long a device may not follow before the alert fires.")


NOT_FOLLOWED_DEFAULT = NotFollowed.model_construct(
    on=True, severity="warning", after=timedelta(minutes=10)
)


class AlertSettings(_Model):
    offline: Offline
    stale: Stale
    battery_low: Battery
    firmware_update: FirmwareUpdate = Field(default_factory=lambda: FIRMWARE_DEFAULT)
    repeat: Span | None = Field(description="The default reminder interval; null: none.")
    max_notifications_per_hour: StrictInt = Field(ge=1, le=MAX_CAP)


SETTING_KEYS = tuple(AlertSettings.model_fields)


# ---------------------------------------------------------------- per device
class Override(_Model):
    """A device's own setting of one rule or built-in alert; a null field uses the site's
    (docs/specs/alerts-per-device.md, Behaviors 2 and 3)."""

    on: StrictBool
    severity: Severity | None = Field(default=None, description="A built-in's severity.")
    percent: Percent | None = Field(default=None, description="`battery-low`'s threshold.")
    levels: Levels | None = Field(default=None, description="A rule's levels.")

    @model_validator(mode="after")
    def _values(self) -> Override:
        if self.levels is not None:
            _values_given(self.levels)
        return self


@dataclass(frozen=True)
class DeviceAlerts:
    off: bool = False
    overrides: dict[str, Override] = field(default_factory=dict)

    def row(self) -> dict[str, Any] | None:
        """The stored row, or None when there is nothing to store."""
        if not self.off and not self.overrides:
            return None
        dumped = {k: v.model_dump(mode="json") for k, v in self.overrides.items()}
        return {"off": self.off, "overrides": dumped}


NO_DEVICE_ALERTS = DeviceAlerts()


def device_alerts_of(row: dict[str, Any]) -> DeviceAlerts:
    overrides = {k: Override.model_validate(v) for k, v in row["overrides"].items()}
    return DeviceAlerts(bool(row["off"]), overrides)


# ---------------------------------------------------------------- the file
def _file_rule(r: ThresholdRule) -> Rule:
    """A file rule as today's engine runs it: one level, at its severity. Not validated."""
    levels = {s: Level.model_construct(on=False, value=None) for s in SEVERITIES}
    levels[r.severity] = Level.model_construct(
        on=True, value=r.below if r.below is not None else r.above
    )
    assert r.id is not None
    return Rule.model_construct(
        id=r.id,
        name=r.name,
        device=r.match.device,
        location=r.match.location,
        property=r.property,
        direction="below" if r.below is not None else "above",
        levels=Levels.model_construct(
            info=levels["info"], warning=levels["warning"], critical=levels["critical"]
        ),
        hysteresis=r.hysteresis,
        hold=r.for_,
        repeat=r.repeat or None,
    )


def _file_settings(cfg: SiteConfig) -> AlertSettings:
    d = cfg.alerts.defaults
    return AlertSettings.model_construct(
        offline=Offline.model_construct(on=d.offline, severity="warning"),
        stale=Stale.model_construct(on=True, severity="warning", after=d.stale_after or None),
        battery_low=Battery.model_construct(
            on=d.battery_low is not None,
            severity="info",
            percent=20 if d.battery_low is None else d.battery_low,
            hysteresis=5,
            repeat=timedelta(days=1),
        ),
        firmware_update=FirmwareUpdate.model_construct(on=d.firmware_update, severity="info"),
        repeat=d.repeat or None,
        max_notifications_per_hour=cfg.alerts.max_notifications_per_hour,
    )


# ---------------------------------------------------------------- reader
class AlertConfig:
    def __init__(self, cfg: SiteConfig) -> None:
        self.cfg = cfg
        self.database = False
        self._settings: AlertSettings | None = None
        self._not_followed: NotFollowed | None = None
        self._rules: dict[str, Rule] = {}
        self._devices: dict[str, DeviceAlerts] = {}

    def load(self, settings: AlertSettings, rules: list[Rule]) -> None:
        self.database = True
        self._settings = settings
        self._rules = {r.id: r for r in rules}

    @property
    def source(self) -> str:
        return "database" if self.database else "config"

    @property
    def settings(self) -> AlertSettings:
        if self._settings is not None:
            return self._settings
        return _file_settings(self.cfg)

    @property
    def not_followed(self) -> NotFollowed:
        return self._not_followed or NOT_FOLLOWED_DEFAULT

    def set_not_followed(self, value: NotFollowed | None) -> None:
        self._not_followed = value

    @property
    def rules(self) -> list[Rule]:
        """The rules in force: the file's in its order, or the database's by name."""
        if self.database:
            return sorted(self._rules.values(), key=lambda r: (r.name.lower(), r.id))
        return [_file_rule(r) for r in self.cfg.alerts.rules if r.id]

    def rule(self, rule_id: str) -> Rule | None:
        if self.database:
            return self._rules.get(rule_id)
        return next((r for r in self.rules if r.id == rule_id), None)

    @property
    def cap(self) -> int:
        return self.settings.max_notifications_per_hour

    @property
    def stale_after_default(self) -> timedelta | None:
        return self.settings.stale.after

    @property
    def devices(self) -> dict[str, DeviceAlerts]:
        return dict(self._devices)

    def device(self, device_id: str) -> DeviceAlerts:
        return self._devices.get(device_id, NO_DEVICE_ALERTS)

    def set_devices(self, changed: dict[str, DeviceAlerts]) -> None:
        for device_id, d in changed.items():
            if d.row() is None:
                self._devices.pop(device_id, None)
            else:
                self._devices[device_id] = d

    def naming(self, location: str) -> list[str]:
        """The ids of the rules that name ``location``."""
        return [r.id for r in self.rules if r.location == location]


# ---------------------------------------------------------------- the switch
@dataclass
class Plan:
    settings: AlertSettings
    rules: list[Rule] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    adjusted: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "settings": self.settings.model_dump(mode="json"),
            "rules": [r.model_dump(mode="json") for r in self.rules],
            "unresolved": self.unresolved,
            "adjusted": self.adjusted,
            "dropped": self.dropped,
        }


def _clamp_span(td: timedelta) -> timedelta:
    td = timedelta(seconds=round(td.total_seconds()))
    return min(max(td, MIN_DURATION), MAX_DURATION)


def _import_name(raw: str, rule_id: str) -> str:
    name = trim(CONTROL.sub("", raw)[:MAX_TEXT])
    return name or rule_id[:MAX_TEXT]


def plan_import(cfg: SiteConfig, registry: Registry, layout: Layout) -> Plan:
    """What the switch stores, per docs/specs/alerts-switch.md Behavior 2."""
    d = cfg.alerts.defaults
    adjusted: list[dict[str, Any]] = []

    def note(rule: str | None, name: str, before: Any, after: Any) -> Any:
        if before != after:
            v = fmt_duration(after) if isinstance(after, timedelta) else after
            adjusted.append({"rule": rule, "field": name, "value": v})
        return after

    def span(rule: str | None, name: str, td: timedelta | None) -> timedelta | None:
        if not td:
            return None
        return note(rule, name, td, _clamp_span(td))

    percent = d.battery_low or None
    settings = AlertSettings.model_validate(
        {
            "offline": {"on": d.offline, "severity": "warning"},
            "stale": {
                "on": True,
                "severity": "warning",
                "after": span(None, "stale.after", d.stale_after),
            },
            "battery_low": {
                "on": percent is not None,
                "severity": "info",
                "percent": 20
                if percent is None
                else note(None, "battery_low.percent", percent, min(max(percent, 1), 99)),
                "hysteresis": 5,
                "repeat": timedelta(days=1),
            },
            "firmware_update": {"on": d.firmware_update, "severity": "info"},
            "repeat": span(None, "repeat", d.repeat),
            "max_notifications_per_hour": note(
                None,
                "max_notifications_per_hour",
                cfg.alerts.max_notifications_per_hour,
                min(cfg.alerts.max_notifications_per_hour, MAX_CAP),
            ),
        }
    )
    plan = Plan(settings, adjusted=adjusted)
    for r in cfg.alerts.rules:
        rid = r.id or ""
        reason = _drop_reason(r, len(plan.rules), layout)
        dev_id = None
        if reason is None and r.match.device:
            dev = registry.get(r.match.device)
            if dev is not None:
                dev_id = dev.id
            elif len(r.match.device) > MAX_DEVICE or CONTROL.search(r.match.device):
                reason = "its device is over 64 characters or holds control characters"
            else:
                dev_id = r.match.device
                plan.unresolved.append(rid)
        if reason is not None:
            plan.dropped.append({"rule": rid, "reason": reason})
            continue
        base = _file_rule(r)
        hold = r.for_ if r.for_ == timedelta(0) else note(rid, "hold", r.for_, _clamp_span(r.for_))
        try:
            rule = Rule.model_validate(
                {
                    **base.model_dump(),
                    "name": note(rid, "name", r.name, _import_name(r.name, rid)),
                    "device": dev_id,
                    "hold": hold,
                    "repeat": span(rid, "repeat", r.repeat),
                }
            )
        except ValidationError as exc:
            plan.dropped.append({"rule": rid, "reason": str(exc.errors()[0]["msg"])})
            continue
        plan.rules.append(rule)
    return plan


def _drop_reason(r: ThresholdRule, kept: int, layout: Layout) -> str | None:
    if kept >= MAX_RULES:
        return f"at most {MAX_RULES} rules"
    bound = r.below if r.below is not None else r.above
    if bound is None or not math.isfinite(bound) or not math.isfinite(r.hysteresis):
        return "its threshold or hysteresis is not a finite number"
    if not 1 <= len(r.property) <= MAX_PROPERTY or CONTROL.search(r.property):
        return "its property is not 1 to 64 characters without control characters"
    if r.match.location and layout.find(r.match.location) is None:
        return f"its location {r.match.location!r} does not exist"
    return None


# ---------------------------------------------------------------- admin
class AlertConfigAdmin:
    """The switch and every change after it. Writes take the locations lock, then ``lock``."""

    def __init__(
        self,
        cfg: SiteConfig,
        conf: AlertConfig,
        storage: Storage,
        registry: Registry,
        alerts: AlertEngine,
        bus: Bus,
        locations: Locations,
    ) -> None:
        self.cfg = cfg
        self.conf = conf
        self.storage = storage
        self.registry = registry
        self.alerts = alerts
        self.bus = bus
        self.locations = locations
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        stored = await self.storage.load_alerts()
        if stored is None:
            return
        settings, rules = stored
        self.conf.load(
            AlertSettings.model_validate(settings), [Rule.model_validate(r) for r in rules]
        )
        nf = await self.storage.load_not_followed()
        self.conf.set_not_followed(None if nf is None else NotFollowed.model_validate(nf))
        stored_devices = await self.storage.load_device_alerts()
        self.conf.set_devices({k: device_alerts_of(v) for k, v in stored_devices.items()})
        self.alerts.reload(fresh=True)  # the file's rules were never in force here
        if "alerts" in self.cfg.model_fields_set:
            log.warning(
                "ignoring the alerts section of config/sensable.yaml: rules and alert settings are "
                "set in Sensable (docs/specs/alerts-switch.md)"
            )

    def plan_import(self) -> Plan:
        if self.conf.database:
            raise AlertConfigError(409, "alerts are already managed here")
        return plan_import(self.cfg, self.registry, self.locations.layout)

    async def import_(self, actor: str) -> Plan:
        async with self.locations.lock, self.lock:
            plan = self.plan_import()
            summary = {
                "rules": len(plan.rules),
                "unresolved": plan.unresolved,
                "dropped": [x["rule"] for x in plan.dropped],
            }
            await self.storage.save_alerts(
                plan.settings.model_dump(mode="json"),
                [r.model_dump(mode="json") for r in plan.rules],
                audits=[(actor, "alerts.import", None, summary)],
                switch=True,
                unmute=[x["rule"] for x in plan.dropped],
            )
            self.conf.load(plan.settings, plan.rules)
            await self._applied(levels=True)
            return plan

    def need_database(self) -> None:
        if not self.conf.database:
            raise AlertConfigError(409, SWITCH_FIRST)

    async def _applied(self, *, levels: bool = False) -> None:
        await self.alerts.rescope(reload=True)
        if levels:
            await self.alerts.store_levels()
        self.bus.publish("site", {})

    async def _save(
        self,
        settings: AlertSettings,
        rules: list[Rule],
        audit: Audit,
        unmute: list[str] | None = None,
        devices: dict[str, DeviceAlerts] | None = None,
        not_followed: NotFollowed | None = None,
    ) -> None:
        devices = devices or {}
        await self.storage.save_alerts(
            settings.model_dump(mode="json"),
            [r.model_dump(mode="json") for r in rules],
            audits=[audit],
            unmute=unmute or [],
            devices={k: d.row() for k, d in devices.items()},
            not_followed=None if not_followed is None else not_followed.model_dump(mode="json"),
        )
        self.conf.load(settings, rules)
        self.conf.set_devices(devices)
        if not_followed is not None:
            self.conf.set_not_followed(not_followed)

    def _overrides_of(self, rule_id: str) -> dict[str, DeviceAlerts]:
        """The devices holding an override of the rule, by id."""
        return {k: d for k, d in self.conf.devices.items() if rule_id in d.overrides}

    async def update_settings(self, actor: str, fields: dict[str, Any]) -> AlertSettings:
        async with self.lock:
            self.need_database()
            current = self.conf.settings
            nf = fields.pop("not_followed", None)
            changed = {k: v for k, v in fields.items() if getattr(current, k) != v}
            new_nf = nf if nf is not None and nf != self.conf.not_followed else None
            if changed or new_nf is not None:
                new = current.model_copy(update=changed)
                detail = {k: v for k, v in new.model_dump(mode="json").items() if k in changed}
                if new_nf is not None:
                    detail["not_followed"] = new_nf.model_dump(mode="json")
                audit = (actor, "alerts.settings", None, detail)
                await self._save(new, self.conf.rules, audit, not_followed=new_nf)
                await self._applied()
            return self.conf.settings

    def _check_refs(self, spec: RuleSpec, current: Rule | None) -> None:
        if spec.location is not None and self.locations.layout.find(spec.location) is None:
            raise AlertConfigError(422, f"unknown location {spec.location!r}")
        if spec.device is None or (current is not None and spec.device == current.device):
            return
        dev = self.registry.by_id.get(spec.device)
        if dev is None or dev.removed:
            raise AlertConfigError(422, f"unknown device {spec.device!r}")

    async def add_rule(self, actor: str, body: RuleSpec | dict[str, Any]) -> Rule:
        spec = body if isinstance(body, RuleSpec) else RuleSpec.model_validate(body)
        async with self.locations.lock, self.lock:
            self.need_database()
            rules = self.conf.rules
            if len(rules) >= MAX_RULES:
                raise AlertConfigError(422, f"at most {MAX_RULES} rules")
            self._check_refs(spec, None)
            taken = {*BUILTIN_RULE_IDS, *(r.id for r in rules)}
            taken |= await self.storage.rule_ids_in_use()
            rule = Rule(id=new_id(spec.name, taken, "rule"), **spec.model_dump())
            await self._save(
                self.conf.settings,
                [*rules, rule],
                (actor, "alert_rule.add", rule.id, rule.model_dump(mode="json")),
            )
            await self._applied()
            return rule

    def _get(self, rule_id: str) -> Rule:
        rule = self.conf.rule(rule_id)
        if rule is None:
            raise AlertConfigError(404, f"no rule {rule_id!r}")
        return rule

    async def update_rule(self, actor: str, rule_id: str, spec: RuleSpec) -> Rule:
        async with self.locations.lock, self.lock:
            self.need_database()
            current = self._get(rule_id)
            self._check_refs(spec, current)
            rule = Rule(id=rule_id, **spec.model_dump())
            rules = [rule if r.id == rule_id else r for r in self.conf.rules]
            detail = rule.model_dump(mode="json")
            cleared: dict[str, DeviceAlerts] = {}
            if (current.property, current.direction) != (rule.property, rule.direction):
                for k, d in self._overrides_of(rule_id).items():
                    ov = d.overrides[rule_id]
                    if ov.levels is not None:
                        ov = ov.model_copy(update={"levels": None})
                        cleared[k] = replace(d, overrides={**d.overrides, rule_id: ov})
            if cleared:
                detail["overrides_cleared"] = sorted(cleared)
            await self._save(
                self.conf.settings,
                rules,
                (actor, "alert_rule.update", rule_id, detail),
                devices=cleared,
            )
            await self._applied()
            return rule

    async def delete_rule(self, actor: str, rule_id: str) -> None:
        async with self.locations.lock, self.lock:
            self.need_database()
            self._get(rule_id)
            rules = [r for r in self.conf.rules if r.id != rule_id]
            held = {
                k: replace(d, overrides={x: v for x, v in d.overrides.items() if x != rule_id})
                for k, d in self._overrides_of(rule_id).items()
            }
            await self._save(
                self.conf.settings,
                rules,
                (
                    actor,
                    "alert_rule.delete",
                    rule_id,
                    {"overrides_deleted": sorted(held)} if held else None,
                ),
                unmute=[rule_id],
                devices=held,
            )
            await self._applied()

    # ------------------------------------------------------------ per device
    def _device(self, dev: Device) -> DeviceAlerts:
        self.need_database()
        if not dev.in_catalog:
            raise AlertConfigError(409, "device is not in its transport's device list")
        return self.conf.device(dev.id)

    def _listed(self, rule_id: str, dev: Device) -> bool:
        """Whether a built-in is offered for the device: `battery-low` only to a battery one,
        `firmware-update` only to one whose transport has firmware updates,
        `automation-not-followed` only to an automation's output."""
        if rule_id == "battery-low":
            return dev.battery_powered
        if rule_id == "firmware-update":
            return self.alerts.firmware_offered(dev)
        if rule_id == "automation-not-followed":
            return self.alerts.is_output(dev)
        return True

    def device_view(self, dev: Device) -> dict[str, Any]:
        """The device's alert settings as `GET /devices/{id}/alerts` answers them."""
        own = self._device(dev)
        s = self.conf.settings
        built: dict[str, Offline | Stale | Battery | FirmwareUpdate | NotFollowed] = {
            "offline": s.offline,
            "stale": s.stale,
            "battery-low": s.battery_low,
            "firmware-update": s.firmware_update,
            "automation-not-followed": self.conf.not_followed,
        }
        out = []
        for rule_id in BUILTIN_RULE_IDS:
            if not self._listed(rule_id, dev):
                continue
            b = built[rule_id]
            site = {
                "on": b.on,
                "severity": b.severity,
                "percent": s.battery_low.percent if rule_id == "battery-low" else None,
                "after": s.stale.after if rule_id == "stale" else None,
                "levels": None,
            }
            engine = self.alerts.builtin[rule_id]
            out.append(
                self._entry(engine.id, engine.name, engine.kind, None, None, True, site, own)
            )
        matching: list[dict[str, Any]] = []
        rest: list[dict[str, Any]] = []
        for r in self.conf.rules:
            applies = self.alerts.applies(r.id, dev)
            if not applies and r.id not in own.overrides:
                continue
            site = {"on": True, "severity": None, "percent": None, "after": None}
            entry = self._entry(
                r.id, r.name, "threshold", r.property, r.direction, applies, site, own
            )
            entry["site"]["levels"] = r.levels
            (matching if applies else rest).append(entry)
        return {"off": own.off, "rules": [*out, *matching, *rest]}

    @staticmethod
    def _entry(
        rule_id: str,
        name: str,
        kind: str,
        prop: str | None,
        direction: str | None,
        applies: bool,
        site: dict[str, Any],
        own: DeviceAlerts,
    ) -> dict[str, Any]:
        return {
            "id": rule_id,
            "name": name,
            "kind": kind,
            "property": prop,
            "direction": direction,
            "applies": applies,
            "site": dict(site),
            "override": own.overrides.get(rule_id),
        }

    async def _store_device(self, dev: Device, new: DeviceAlerts, audit: Audit) -> None:
        await self.storage.save_device_alerts(dev.id, new.row(), audit)
        self.conf.set_devices({dev.id: new})
        await self.alerts.rescope()
        self.bus.publish("site", {})

    async def set_off(self, actor: str, dev: Device, off: bool) -> None:
        async with self.locations.lock, self.lock:
            own = self._device(dev)
            if own.off == off:
                return
            await self._store_device(
                dev, replace(own, off=off), (actor, "device.alerts", dev.id, {"off": off})
            )

    def _check_override(self, rule_id: str, dev: Device, ov: Override) -> None:
        if rule_id in BUILTIN_RULE_IDS:
            if not self._listed(rule_id, dev):
                if rule_id == "firmware-update":
                    raise AlertConfigError(409, "This device's transport has no firmware updates")
                if rule_id == "automation-not-followed":
                    raise AlertConfigError(409, "This device is not the output of an automation")
                raise AlertConfigError(409, "the device has no battery")
            if ov.levels is not None:
                raise AlertConfigError(422, "levels: only a rule has levels")
            if ov.percent is not None and rule_id != "battery-low":
                raise AlertConfigError(422, "percent: only battery-low has a percent")
            return
        rule = self.conf.rule(rule_id)
        if rule is None:
            raise AlertConfigError(404, f"no rule {rule_id!r}")
        if not self.alerts.applies(rule_id, dev):
            raise AlertConfigError(409, f"rule {rule_id!r} does not match the device")
        if ov.severity is not None:
            raise AlertConfigError(422, "severity: a rule's severities are its levels")
        if ov.percent is not None:
            raise AlertConfigError(422, "percent: only battery-low has a percent")
        if ov.levels is not None:
            try:
                check_order(ov.levels, rule.direction)
            except ValueError as exc:
                raise AlertConfigError(422, f"levels: {exc}") from None

    async def set_override(
        self, actor: str, dev: Device, rule_id: str, body: Override | dict[str, Any]
    ) -> None:
        ov = body if isinstance(body, Override) else Override.model_validate(body)
        async with self.locations.lock, self.lock:
            own = self._device(dev)
            self._check_override(rule_id, dev, ov)
            new = replace(own, overrides={**own.overrides, rule_id: ov})
            audit = (
                actor,
                "alert_override.set",
                f"{dev.id}|{rule_id}",
                ov.model_dump(mode="json"),
            )
            await self._store_device(dev, new, audit)

    async def delete_override(self, actor: str, dev: Device, rule_id: str) -> None:
        async with self.locations.lock, self.lock:
            own = self._device(dev)
            if rule_id not in own.overrides:
                raise AlertConfigError(404, f"the device holds no override of {rule_id!r}")
            new = replace(own, overrides={k: v for k, v in own.overrides.items() if k != rule_id})
            audit = (actor, "alert_override.delete", f"{dev.id}|{rule_id}", None)
            await self._store_device(dev, new, audit)
