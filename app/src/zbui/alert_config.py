# SPDX-License-Identifier: Apache-2.0
"""The `alerts` area: rules, the built-in alerts' settings, the default repeat and the
notification cap (docs/specs/alerts-switch.md).

``AlertConfig`` answers what is in force: the `alerts` section of ``config/zbui.yaml`` until an
admin switches the area into zbui's database, then the database. ``AlertConfigAdmin`` is the
switch and every change after it; each change is committed, then loaded into ``AlertConfig``,
and the alert engine re-evaluates active alerts against it.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import math
from dataclasses import dataclass, field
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
    from .registry import Registry
    from .storage.repo import Storage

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
SWITCH_FIRST = "alerts come from config/zbui.yaml; switch with POST /api/v1/alerts/import first"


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
        on = []
        for sev in SEVERITIES:
            lv: Level = getattr(self.levels, sev)
            if lv.on:
                if lv.value is None:
                    raise ValueError(f"level {sev} is on, so it needs a value")
                on.append(lv.value)
        rising = self.direction == "above"
        for a, b in itertools.pairwise(on):
            if (b <= a) if rising else (b >= a):
                order = "rise" if rising else "fall"
                raise ValueError(f"the levels that are on must {order} from info to critical")
        return self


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


class AlertSettings(_Model):
    offline: Offline
    stale: Stale
    battery_low: Battery
    repeat: Span | None = Field(description="The default reminder interval; null: none.")
    max_notifications_per_hour: StrictInt = Field(ge=1, le=MAX_CAP)


SETTING_KEYS = tuple(AlertSettings.model_fields)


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
        repeat=d.repeat or None,
        max_notifications_per_hour=cfg.alerts.max_notifications_per_hour,
    )


# ---------------------------------------------------------------- reader
class AlertConfig:
    def __init__(self, cfg: SiteConfig) -> None:
        self.cfg = cfg
        self.database = False
        self._settings: AlertSettings | None = None
        self._rules: dict[str, Rule] = {}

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
        return f"zbui keeps at most {MAX_RULES} rules"
    bound = r.below if r.below is not None else r.above
    if bound is None or not math.isfinite(bound) or not math.isfinite(r.hysteresis):
        return "its threshold or hysteresis is not a finite number"
    if not 1 <= len(r.property) <= MAX_PROPERTY or CONTROL.search(r.property):
        return "its property is not 1 to 64 characters without control characters"
    if r.match.location and layout.find(r.match.location) is None:
        return f"its location {r.match.location!r} does not exist in zbui"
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
        self.alerts.reload(fresh=True)  # the file's rules were never in force here
        if "alerts" in self.cfg.model_fields_set:
            log.warning(
                "ignoring the alerts section of config/zbui.yaml: rules and alert settings are "
                "set in zbui (docs/specs/alerts-switch.md)"
            )

    def plan_import(self) -> Plan:
        if self.conf.database:
            raise AlertConfigError(409, "alerts are already managed in zbui")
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

    def _need_database(self) -> None:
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
        audit: tuple[str, str, str | None, dict[str, Any] | None],
        unmute: list[str] | None = None,
    ) -> None:
        await self.storage.save_alerts(
            settings.model_dump(mode="json"),
            [r.model_dump(mode="json") for r in rules],
            audits=[audit],
            unmute=unmute or [],
        )
        self.conf.load(settings, rules)

    async def update_settings(self, actor: str, fields: dict[str, Any]) -> AlertSettings:
        async with self.lock:
            self._need_database()
            current = self.conf.settings
            changed = {k: v for k, v in fields.items() if getattr(current, k) != v}
            if changed:
                new = current.model_copy(update=changed)
                detail = {k: v for k, v in new.model_dump(mode="json").items() if k in changed}
                await self._save(new, self.conf.rules, (actor, "alerts.settings", None, detail))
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
            self._need_database()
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
            self._need_database()
            current = self._get(rule_id)
            self._check_refs(spec, current)
            rule = Rule(id=rule_id, **spec.model_dump())
            rules = [rule if r.id == rule_id else r for r in self.conf.rules]
            await self._save(
                self.conf.settings,
                rules,
                (actor, "alert_rule.update", rule_id, rule.model_dump(mode="json")),
            )
            await self._applied()
            return rule

    async def delete_rule(self, actor: str, rule_id: str) -> None:
        async with self.locations.lock, self.lock:
            self._need_database()
            self._get(rule_id)
            rules = [r for r in self.conf.rules if r.id != rule_id]
            await self._save(
                self.conf.settings,
                rules,
                (actor, "alert_rule.delete", rule_id, None),
                unmute=[rule_id],
            )
            await self._applied()
