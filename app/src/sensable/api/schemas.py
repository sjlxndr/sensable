# SPDX-License-Identifier: Apache-2.0
"""API models. Timestamps are RFC 3339 UTC; values are SI/metric as devices report them."""

from __future__ import annotations

import base64
import binascii
import unicodedata
from datetime import datetime, timedelta
from typing import Annotated, Any, ClassVar, Generic, Literal, TypeVar

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from ..alert_config import (
    AlertSettings,
    Battery,
    FirmwareUpdate,
    Levels,
    NotFollowed,
    Offline,
    Override,
    Rule,
    Severity,
    Span,
    Stale,
)
from ..config import Latitude, Longitude, check_timezone, fmt_duration, parse_duration
from ..designations.kind import from_context as types_from_context
from ..designations.kind import validate as validate_designation
from ..panels.kind import check_kind, check_settings
from ..schedule import DAYS, Day
from ..text import clean_text

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = Field(None, description="Pass as `cursor` to get the next page.")


class LocationOut(BaseModel):
    id: str
    name: str
    parent: str | None = None


class TransportFact(BaseModel):
    label: str
    value: Any


class TransportOut(BaseModel):
    """An enabled transport (docs/specs/transports.md)."""

    kind: str
    title: str
    experimental: bool
    capabilities: list[str]
    connected: bool = Field(description="Whether its MQTT connection is up.")
    upstream: Literal["online", "offline"] | None = Field(
        description="What the transport says of the network behind it; null when it says nothing."
    )
    facts: list[TransportFact] = Field(description="Labeled facts for the Settings page.")
    details: dict[str, Any] = Field(description="Read only by the transport's own web code.")


class LocationIn(BaseModel):
    name: str = Field(description="Leading and trailing whitespace is trimmed; 1 to 60 characters.")
    parent: str | None = Field(None, description="Parent location id; omit for top level.")


class LocationPatchIn(BaseModel):
    name: str | None = Field(None, description="New name; omit to leave it as is.")
    parent: str | None = Field(
        None, description="New parent id, or null for top level; omit to leave it as is."
    )


class LocationOrderIn(BaseModel):
    ids: list[str] = Field(description="Every location id exactly once, in the new order.")


class LocationImportOut(BaseModel):
    locations: int = Field(description="Locations copied from the config.")
    devices: int = Field(description="Device locations copied: catalog devices that have one.")
    unresolved: list[str] = Field(
        description="`devices` keys with a location that match no device in the catalog."
    )


class DeviceSettingsImportOut(BaseModel):
    devices: int = Field(description="Devices with at least one setting copied.")
    panels: int = Field(description="Panels copied.")
    unresolved: list[str] = Field(
        description="Config paths not copied: `devices` entries holding a setting whose key "
        "matches no device in the device list, or is the friendly-name key of a device whose ID "
        "key wins; and, for a panel its kind does not copy, the path its kind names under "
        "`panels.<id>.settings`."
    )
    unresolved_optional: list[str] = Field(
        description="Paths under `panels.<id>.settings` of an entry whose device matches none in "
        "the list; the panel is copied without it."
    )
    invalid: list[str] = Field(
        description="Config paths Sensable would refuse, each with the reason. The switch answers "
        "422 with this body, writing nothing, while any are listed."
    )


class _Forbid(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeviceSettingsIn(_Forbid):
    hidden: bool | None = Field(None, description="Omit to leave it as is.")
    stale_after: str | StrictInt | StrictFloat | None = Field(
        None,
        description="`30m`, `2h`, `1.5h`, `1d` or a number of seconds; whole seconds from 1 "
        "minute to 365 days. Null clears it, so the site default applies; omit to leave it as is.",
    )
    designation: Any = Field(
        None,
        description="One of the installed designation types. Null removes it; omit to leave it "
        "as is.",
    )
    card_properties: list[StrictStr] | None = Field(
        None,
        min_length=1,
        max_length=4,
        description="The readings the device's card shows, in order: one to four property names "
        "the device publishes, of type numeric, binary or enum, or one its stored list already "
        "holds. Null goes back to the automatic choice; omit to leave it as is.",
    )

    label: StrictStr | None = Field(
        None,
        description="The name Sensable shows for the device: trimmed, 1 to 60 characters, no control "
        "characters. Null shows its friendly name; omit to leave it as is.",
    )

    @field_validator("label")
    @classmethod
    def _label(cls, v: str | None) -> str | None:
        return clean_text(v, "label") if v is not None else None

    @field_validator("card_properties")
    @classmethod
    def _once_each(cls, v: list[str] | None) -> list[str] | None:
        if v is not None and len(set(v)) != len(v):
            raise ValueError("each property may appear once")
        return v

    @field_validator("designation")
    @classmethod
    def _designation(cls, v: Any, info: ValidationInfo) -> Any:
        return validate_designation(v, types_from_context(info), "ModelIn")


class DeviceSettingsOut(BaseModel):
    hidden: bool
    stale_after: str | None = Field(description="Null when the site default applies.")
    designation: Any = Field(description="Null when there is none or its type is not installed.")
    card_properties: list[str] | None = Field(
        description="The readings the device's card shows, in order; null for the automatic choice."
    )
    label: str | None = Field(description="The device's label; null shows its friendly name.")


class DeviceKindIn(_Forbid):
    name: StrictStr = Field(
        description="Trimmed; 1 to 40 characters with no control characters, unlike every other "
        "kind's name ignoring case."
    )


class DeviceKindOut(BaseModel):
    id: str = Field(description="Derived from the name when the kind is added; never changes.")
    name: str
    used_by: int = Field(
        description="How many devices in their transports' device lists carry a designation of "
        "the kind."
    )


class HiddenDeviceOut(BaseModel):
    id: str
    label: str


class PanelIn(_Forbid):
    """``settings`` is validated with the kind's ``SettingsIn`` (docs/specs/kind-add-ons.md)."""

    kind: str = Field(description="One of the installed panel kinds.")
    location_id: str | None = Field(
        description="An existing location, or null for the top of the home page."
    )
    title: str = Field(description="Trimmed; 1 to 60 characters with no control characters.")
    settings: Any = Field(description="The kind's settings.")

    _kind = field_validator("kind")(classmethod(check_kind))
    _settings = field_validator("settings")(check_settings("SettingsIn"))


class PanelPutIn(_Forbid):
    location_id: str | None = Field(
        description="An existing location, or null for the top of the home page; a new one "
        "moves it to the end there."
    )
    title: str = Field(description="Trimmed; 1 to 60 characters with no control characters.")
    settings: Any = Field(
        description="The panel's kind's settings. An entry equal to one the panel holds is kept "
        "even while it is unavailable."
    )


class PanelOrderIn(_Forbid):
    ids: list[str] = Field(
        description="Every panel id of the location, or of the home page, exactly once, in the "
        "new order."
    )


class DeviceLocationIn(BaseModel):
    location: str | None = Field(description="Location id, or null for none.")


class SiteOut(BaseModel):
    app_name: str = Field(
        description="The app's own name, from `app_name` in config/sensable.yaml, or Sensable "
        "(docs/specs/app-name.md)."
    )
    name: str
    timezone: str
    has_location: bool = Field(
        description="Whether the site has a latitude and longitude, which sunrise and sunset "
        "events need; the coordinates themselves are for admins (`GET /site/settings`)."
    )
    units: dict[str, str]
    features: dict[str, bool]
    locations: list[LocationOut]
    locations_source: Literal["config", "database"] = Field(
        description="`config` while config/sensable.yaml sets locations; `database` once an admin "
        "has moved them into Sensable (ADR-0017)."
    )
    device_settings_source: Literal["config", "database"] = Field(
        description="`config` while config/sensable.yaml sets hidden, stale_after and panels; "
        "`database` once an admin has moved them into Sensable (docs/specs/device-settings.md)."
    )
    features_source: Literal["config", "database"] = Field(
        description="`config` while config/sensable.yaml and .env set control, pairing, metrics "
        "and firmware updates; `database` once an admin has moved them into Sensable "
        "(docs/specs/features-switch.md)."
    )
    users_source: Literal["config", "database"] | None = Field(
        description="`config` while config/sensable.yaml lists every user; `database` once an admin "
        "has moved viewers and operators into Sensable; null under the LAN-only verifier, which "
        "checks no list (docs/specs/users-in-zbui.md)."
    )
    alerts_source: Literal["config", "database"] = Field(
        description="`config` while config/sensable.yaml sets alert rules and settings; `database` "
        "once an admin has moved them into Sensable (docs/specs/alerts-switch.md)."
    )
    stale_after_default: str | None = Field(
        description="`alerts.defaults.stale_after`; null when the site has no default, so only "
        "devices with their own stale-after raise stale alerts."
    )
    transports: list[TransportOut]
    version: str
    branding: Branding = Field(
        description="How the installed app presents itself (docs/specs/site-settings.md)."
    )
    apple_touch_icon: str = Field(
        description="The URL of the Apple touch icon in force: the built-in file, or the one an "
        "admin set (docs/specs/app-icons.md)."
    )


class PropertyOut(BaseModel):
    property: str
    type: str
    name: str
    label: str | None = None
    unit: str | None = None
    access: int
    writable: bool
    diagnostic: bool
    value_min: float | None = None
    value_max: float | None = None
    value_step: float | None = None
    value_on: Any = None
    value_off: Any = None
    values: list[Any] | None = None
    description: str | None = None
    category: str | None = None
    group: str | None = None
    derived: bool = Field(
        False,
        description="Computed by Sensable from other properties (docs/specs/derived-humidity.md).",
    )
    source: Literal["self-description", "inference", "derived"] = Field(
        description="The layer the spec comes from below any override: the transport's "
        "description, inference from a reported value, or computed by Sensable."
    )
    override: dict[str, Any] | None = Field(
        None,
        description="An admin's override, the fields it names; a field it names comes from the "
        "override, any other from `source`.",
    )
    below: dict[str, Any] | None = Field(
        None,
        description="With an override, each field it names with its value in the spec below the "
        "override (`settable` as whether that spec is settable, a field it lacks as null); null "
        "without one.",
    )


# Integers within the range a JavaScript number holds exactly; a larger one is read as a float.
_SAFE = 2**53
_Number = (
    Annotated[StrictInt, Field(ge=-_SAFE, le=_SAFE)]
    | Annotated[StrictFloat, Field(allow_inf_nan=False)]
)
_Positive = (
    Annotated[StrictInt, Field(gt=0, le=_SAFE)]
    | Annotated[StrictFloat, Field(gt=0, allow_inf_nan=False)]
)
_Text = Annotated[StrictStr, Field(min_length=1, max_length=64)]


class PropertyOverrideIn(BaseModel):
    """An admin's override of one property's spec: each field named replaces that field of the
    spec below it, and ``null`` overrides it to none (docs/specs/transports.md)."""

    model_config = ConfigDict(extra="forbid")

    label: Annotated[StrictStr, Field(min_length=1, max_length=60)] | None = None
    unit: Annotated[StrictStr, Field(min_length=1, max_length=16)] | None = None
    type: Literal["numeric", "binary", "enum", "text"] | None = None
    category: Literal["config", "diagnostic"] | None = None
    value_min: _Number | None = None
    value_max: _Number | None = None
    value_step: _Positive | None = None
    value_on: _Text | StrictBool | _Number | None = None
    value_off: _Text | StrictBool | _Number | None = None
    values: Annotated[list[_Text | _Number], Field(min_length=1, max_length=64)] | None = None
    settable: StrictBool | None = None

    @field_validator("type", "settable")
    @classmethod
    def _not_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("may not be null")
        return v

    @model_validator(mode="after")
    def _names_a_field(self) -> PropertyOverrideIn:
        if not self.model_fields_set:
            raise ValueError("an override names at least one field")
        return self

    def fields(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.model_fields_set}


class PanelOut(BaseModel):
    kind: str
    installed: bool = Field(
        description="Whether the panel's kind is installed; when it is not, `available` is false "
        "and `settings` null."
    )
    id: str
    location_id: str | None = Field(description="Null for a panel at the top of the home page.")
    title: str
    available: bool = Field(
        description="Whether at least one line's device is in the device list and not hidden."
    )
    placed: bool = Field(
        description="Whether the panel has a place on a page: `location_id` is null or names a "
        "location that exists."
    )
    settings: Any = Field(
        description="The kind's settings. Null for an unavailable panel unless the reader is an "
        "admin, and for a panel whose kind is not installed."
    )


class FirmwareStatusOut(BaseModel):
    state: Literal["current", "available", "scheduled", "updating"] = Field(
        description="No update known; one is available; one starts at the device's next check; "
        "one is running."
    )
    installed: str | None = Field(description="The version installed, as the transport gives it.")
    available: str | None = Field(description="The version on offer, as the transport gives it.")
    progress: float | None = Field(description="0 to 100, while updating.")
    remaining: int | None = Field(description="Seconds, while updating: the transport's estimate.")
    notes: str | None = Field(description="The release notes of the version on offer.")
    source: str | None = Field(description="Where the version on offer comes from.")


class FirmwareRequestOut(BaseModel):
    """A firmware check or update Sensable sent (docs/specs/firmware-updates.md)."""

    id: str = Field(description="A random UUID.")
    device: str
    action: Literal["check", "update"]
    status: Literal["pending", "ok", "error", "unknown"] = Field(
        description="`unknown` when the transport did not answer within the limit."
    )
    created: datetime
    deadline: datetime | None = Field(
        description="When Sensable stops waiting for the answer, while pending; otherwise null."
    )
    ended: datetime | None
    error: str | None = Field(description="The transport's error text for an `error`.")
    update_available: bool | None = Field(
        description="For a check that ended `ok`: whether the transport found an update; null "
        "when it did not say."
    )


class DeviceOut(BaseModel):
    id: str = Field(
        description="`<namespace>:<id>`: for Zigbee2MQTT `zigbee:<IEEE address>`, or "
        "`zigbee:unknown-<hash>` before Zigbee2MQTT lists it."
    )
    friendly_name: str
    label: str
    location: LocationOut | None
    type: str | None
    model: str | None
    vendor: str | None
    description: str | None
    power_source: str | None
    battery_powered: bool
    in_catalog: bool
    transport: str = Field(description="The kind of the transport that owns the device.")
    availability: Literal["online", "offline"] | None
    last_seen: datetime | None
    properties: list[PropertyOut]
    state: dict[str, Any] = Field(
        description="Latest merged payload as published by Z2M, plus derived properties "
        "(null when the latest message could not give one)."
    )
    stale_after: str | None = Field(
        description="The device's own stale-after; null when it uses the site default."
    )
    designation: Any = Field(description="Null when there is none or its type is not installed.")
    card_properties: list[str] | None = Field(
        description="The readings chosen for the device's card, in order; the card leaves out any "
        "it cannot show now. Null for the automatic choice (docs/specs/card-properties.md)."
    )
    stored_label: str | None = Field(
        description="The label set in Sensable; null when there is none, and before device settings "
        "are managed in Sensable (docs/specs/device-labels.md). `label` is the name shown."
    )
    firmware: FirmwareStatusOut | None = Field(
        description="What the device says about its firmware; null when its transport is off, "
        "has no firmware updates, or the device reports none (docs/specs/firmware-updates.md)."
    )


class PointOut(BaseModel):
    ts: datetime
    value: float | None
    min: float | None = None
    max: float | None = None
    count: int | None = None


class SeriesOut(BaseModel):
    device_id: str
    property: str
    unit: str | None
    resolution: Literal["raw", "hour"]
    from_: datetime = Field(alias="from")
    to: datetime
    items: list[PointOut]

    model_config = {"populate_by_name": True}


class MessageOut(BaseModel):
    id: int
    ts: datetime
    payload: dict[str, Any]


class AlertRuleOut(BaseModel):
    id: str
    name: str
    kind: str
    severity: str


class AlertAckOut(BaseModel):
    at: datetime
    until: datetime | None = Field(description="Null: until the alert clears.")
    by: str | None = Field(
        description="Who acknowledged it; null unless the site has more than one user."
    )


class AlertOut(BaseModel):
    rule_id: str
    rule_name: str
    rule_kind: str
    severity: str
    state: Literal["pending", "firing"]
    since: datetime
    device_id: str
    device_label: str
    location: str | None
    property: str | None
    value: float | None
    acknowledged: AlertAckOut | None = Field(
        description="Null unless the alert fires and is acknowledged (docs/specs/alerts-ack.md)."
    )


class AlertUnackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: str = Field(max_length=128)
    device_id: str = Field(max_length=64)


class AlertAckIn(AlertUnackIn):
    for_: Span | None = Field(
        alias="for",
        description="How long, from 1 minute to 365 days (such as `4h`); null: until it clears.",
    )


class AlertEventOut(BaseModel):
    id: int
    ts: datetime
    rule_id: str
    device_id: str
    kind: Literal["fired", "escalated", "eased", "resolved", "reminder"]
    severity: str
    title: str
    body: str
    value: float | None


class DeviceNameOut(BaseModel):
    name: str = Field(description="The device's new friendly name at its transport.")
    name_refs: list[str] = Field(
        description="Config paths and alert rules (`alert rule <name>`) naming the device by this "
        "friendly name; a rename leaves them matching nothing."
    )
    id_label: str | None = Field(
        description="The label Sensable shows for the device after a rename: its stored label once "
        "device settings are managed in Sensable, else `devices.<device ID>.label`."
    )


class RenameIn(BaseModel):
    name: str = Field(description="New friendly name; leading and trailing whitespace is trimmed.")


class RenameOut(BaseModel):
    from_: str = Field(serialization_alias="from", description="Friendly name before the rename.")
    to: str


class CommandIn(BaseModel):
    property: str = Field(description="A writable property from the device's property specs.")
    value: Any


OnOff = Literal["on", "off"]


class AutomationRuleIn(BaseModel):
    """One rule of an output (docs/specs/automations.md)."""

    model_config = ConfigDict(extra="forbid")

    sensor: str = Field(description="The id of the device whose reading the rule reads.")
    property: str = Field(description="One of the sensor's numeric properties.")
    op: Literal["below", "above"]
    value: float = Field(allow_inf_nan=False, description="In the property's unit.")
    hold: int = Field(
        0, ge=0, le=86400, description="Seconds the readings must stay past the value."
    )
    set: OnOff = Field(description="The output value the rule asks for while it holds.")


class AutomationEventIn(BaseModel):
    """One scheduled event of an output (docs/specs/scheduled-events.md)."""

    model_config = ConfigDict(extra="forbid")

    set: OnOff = Field(description="The value the event sets.")
    at: Literal["time", "sunrise", "sunset"]
    time: str | None = Field(
        None,
        pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$",
        description="`HH:MM` in the site's time zone, for `at: time` only.",
    )
    offset: StrictInt = Field(
        0, ge=-180, le=180, description="Minutes after sunrise or sunset; negative is before."
    )
    days: list[Day] = Field(
        default_factory=lambda: list(DAYS),
        min_length=1,
        description="The days of the week it occurs on.",
    )

    @model_validator(mode="after")
    def _fits(self) -> AutomationEventIn:
        if self.at == "time":
            if self.time is None:
                raise ValueError("`time` is required for at: time")
            if self.offset != 0:
                raise ValueError("`offset` is for sunrise and sunset")
        elif self.time is not None:
            raise ValueError("`time` is for at: time")
        if len(set(self.days)) != len(self.days):
            raise ValueError("`days` repeats a day")
        return self


class AutomationIn(BaseModel):
    """An output's settings and rules, replacing any it has."""

    model_config = ConfigDict(extra="forbid")

    winner: OnOff = Field(description="The value sent when holding rules disagree.")
    fallback: OnOff = Field(description="The value sent while a rule's sensor is quiet.")
    pause_for: int = Field(
        3600, ge=60, le=86400, description="Seconds a hand switch pauses the rules for."
    )
    rules: list[AutomationRuleIn] = Field(max_length=20)
    events: list[AutomationEventIn] = Field(
        max_length=20,
        description="Scheduled events (docs/specs/scheduled-events.md); an output needs at least "
        "one rule or one event.",
    )

    @model_validator(mode="after")
    def _something(self) -> AutomationIn:
        if not self.rules and not self.events:
            raise ValueError("an output needs at least one rule or one event")
        return self


class AutomationRuleOut(BaseModel):
    id: int
    sensor: str
    property: str
    op: Literal["below", "above"]
    value: float
    hold: int
    set: OnOff


class AutomationEventOut(BaseModel):
    id: int
    set: OnOff
    at: Literal["time", "sunrise", "sunset"]
    time: str | None
    offset: int
    days: list[Day]


class AutomationOccurrenceOut(BaseModel):
    value: OnOff
    at: datetime


class AutomationStatusOut(BaseModel):
    reason: Literal["rule", "fallback", "winner", "event", "idle", "paused", "control_off"]
    value: OnOff | None = Field(description="The wanted value; null when there is none.")
    rule: int | None = Field(description="The first holding rule asking for it, for `rule`.")
    sensor: str | None = Field(description="The quiet sensor, for `fallback`.")
    since: datetime | None = Field(description="When this status began.")
    trying_since: datetime | None = Field(
        description="When the first try for the wanted value started, while the device has not "
        "followed it (docs/specs/scheduled-events.md)."
    )
    tries: int = Field(description="Tries for the wanted value since `trying_since`.")


class AutomationOut(BaseModel):
    """An output: a device's on/off property that rules set (docs/specs/automations.md)."""

    property: str
    winner: OnOff
    fallback: OnOff
    pause_for: int
    paused_until: datetime | None
    rules: list[AutomationRuleOut]
    events: list[AutomationEventOut]
    scheduled: AutomationOccurrenceOut | None = Field(
        description="The value the last occurrence set, while it is still wanted."
    )
    next: AutomationOccurrenceOut | None = Field(
        description="The next occurrence, or null when there is none within 8 days."
    )
    status: AutomationStatusOut


class RemoteSettingIn(BaseModel):
    value: Any = Field(description="A value the setting's description takes.")


class RemoteRequest(BaseModel):
    """A change asked of one setting of one device (docs/specs/remote-settings.md)."""

    id: str = Field(description="A random UUID.")
    device: str
    key: str
    value: Any
    status: Literal["pending", "applied", "not_confirmed", "replaced", "cancelled", "failed"]
    sends: int = Field(description="Sends so far, the first included.")
    made_at: datetime
    ended_at: datetime | None


class RemoteSettingOut(BaseModel):
    """A setting a transport can write on the device, with its latest request."""

    key: str
    label: str
    type: Literal["number", "boolean", "choice"]
    min: float | None
    max: float | None
    step: float | None
    unit: str | None
    choices: list[Any] | None
    description: str | None
    value: Any = Field(description="The device's last reported value; null when none.")
    request: RemoteRequest | None


class CommandIntent(BaseModel):
    """What Sensable asked one property of one device to become (docs/specs/command-tracking.md)."""

    id: str = Field(description="A random UUID.")
    device: str
    property: str
    value: Any
    status: Literal["pending", "applied", "not_confirmed", "replaced"]
    sends: int = Field(description="Sends so far, the first included.")
    max_sends: int
    created: datetime
    deadline: datetime | None = Field(
        description="When the current wait ends, while pending; otherwise null."
    )
    ended: datetime | None


class CommandOut(BaseModel):
    status: Literal["pending", "sent"] = Field(
        description="`pending` with the intent for an absolute value; `sent` for a `TOGGLE`, "
        "which is not tracked."
    )
    payload: dict[str, Any]
    intent: CommandIntent | None


Theme = Literal["system", "light", "dark"]
Clock = Literal["12h", "24h"]
RangeHours = Literal[6, 24, 168, 720, 8760]


class PushPrefs(BaseModel):
    enabled: bool = True
    min_severity: Severity = "warning"
    resolved: bool = True
    muted_rules: list[str] = Field(default_factory=list, max_length=210)
    muted_locations: list[str] = Field(
        default_factory=list,
        max_length=200,
        description="Location ids; a muted location also mutes the locations inside it.",
    )
    sticky_critical: StrictBool = Field(
        True, description="A critical alert's notification stays on screen until dismissed."
    )

    model_config = {"extra": "forbid"}


class DisplayPrefs(BaseModel):
    theme: Theme = "system"
    clock: Clock | None = Field(
        None, description="12- or 24-hour time; null follows the browser's locale."
    )
    range_hours: RangeHours = Field(
        24, description="The time range charts start at, in hours; the last one picked."
    )

    model_config = {"extra": "forbid"}


class FeaturesValues(BaseModel):
    control: bool = Field(
        description="Operators may send commands to writable devices and change the "
        "settings stored on devices."
    )
    pairing: bool = Field(description="Admins may open permit join and remove devices.")
    metrics: bool = Field(description="Prometheus metrics at /metrics, with no role check.")
    firmware: bool = Field(description="Admins may check for and install firmware updates.")


class FeatureChange(BaseModel):
    by: str = Field(description="The admin's email.")
    at: datetime
    value: bool


class FeaturesOut(FeaturesValues):
    source: Literal["config", "database"]
    changed: dict[str, FeatureChange | None] = Field(
        description="Per key, the latest change in Sensable; null before the switch."
    )


class FeaturesIn(BaseModel):
    control: StrictBool | SkipJsonSchema[None] = None
    pairing: StrictBool | SkipJsonSchema[None] = None
    metrics: StrictBool | SkipJsonSchema[None] = None
    firmware: StrictBool | SkipJsonSchema[None] = None

    model_config = ConfigDict(extra="forbid")

    @field_validator("control", "pairing", "metrics", "firmware", mode="before")
    @classmethod
    def _not_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("must be true or false; leave the key out to keep its value")
        return v


class PrefsIn(BaseModel):
    units: Literal["celsius", "fahrenheit"] | None = None
    push: PushPrefs = Field(default_factory=PushPrefs)
    display: DisplayPrefs = Field(default_factory=DisplayPrefs)

    model_config = {"extra": "forbid"}


class PushSubscriptionOut(BaseModel):
    id: str
    endpoint_host: str
    user_agent: str | None
    created_at: datetime
    last_success_at: datetime | None


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=255)
    auth: str = Field(min_length=1, max_length=255)


class PushSubscriptionIn(BaseModel):
    """The browser's ``PushSubscription.toJSON()``."""

    endpoint: HttpUrl
    expirationTime: AwareDatetime | float | None = None
    keys: PushKeys


class MeOut(BaseModel):
    email: str
    roles: list[str]
    prefs: PrefsIn
    vapid_public_key: str | None = Field(
        description="applicationServerKey for PushManager.subscribe(); null if push is disabled."
    )
    push_subscriptions: list[PushSubscriptionOut]


# ---------------------------------------------------------------- alerts area
class AlertRuleConfigOut(Rule):
    device_found: bool = Field(
        description="False when the rule names a device Sensable does not know; it matches nothing."
    )


class DeviceAlertsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    off: StrictBool = Field(description="True turns every alert off for the device.")


class AlertSiteOut(BaseModel):
    """What the device uses with no override of the rule."""

    on: bool
    severity: Severity | None = Field(description="A built-in's severity.")
    percent: float | None = Field(description="`battery-low`'s threshold.")
    after: Span | None = Field(description="`stale`'s default stale-after.")
    levels: Levels | None = Field(description="A rule's levels.")


class DeviceAlertRuleOut(BaseModel):
    id: str
    name: str
    kind: Literal["threshold", "offline", "stale", "battery", "firmware", "automation"]
    property: str | None
    direction: Literal["above", "below"] | None
    applies: bool = Field(description="Whether the rule matches the device.")
    site: AlertSiteOut
    override: Override | None = Field(description="The device's own setting, or null.")


class DeviceAlertsOut(BaseModel):
    off: bool = Field(description="Whether every alert is off for the device.")
    rules: list[DeviceAlertRuleOut] = Field(
        description="The built-ins, then the rules that match the device by name, then the "
        "rules it holds an override of that no longer match, by name."
    )


class AlertsOut(BaseModel):
    source: Literal["config", "database"]
    settings: AlertSettings
    not_followed: NotFollowed = Field(
        description="`automation-not-followed`'s settings (docs/specs/automation-not-followed.md)."
    )
    rules: list[AlertRuleConfigOut]


class AlertAdjusted(BaseModel):
    rule: str | None = Field(description="The rule's id; null for a site-wide setting.")
    field: str
    value: Any = Field(description="What the switch stores in its place.")


class AlertDropped(BaseModel):
    rule: str
    reason: str


class AlertsImportOut(BaseModel):
    settings: AlertSettings
    rules: list[Rule]
    unresolved: list[str] = Field(description="Rules whose device Sensable does not know.")
    adjusted: list[AlertAdjusted]
    dropped: list[AlertDropped] = Field(description="Rules the switch does not copy.")


def _present(v: Any) -> Any:
    if v is None:
        raise ValueError("must not be null; leave the key out to keep its value")
    return v


class AlertSettingsIn(BaseModel):
    """Any of the settings; a key left out keeps its value."""

    offline: Offline | SkipJsonSchema[None] = None
    stale: Stale | SkipJsonSchema[None] = None
    battery_low: Battery | SkipJsonSchema[None] = None
    firmware_update: FirmwareUpdate | SkipJsonSchema[None] = None
    not_followed: NotFollowed | SkipJsonSchema[None] = None
    repeat: Span | None = Field(None, description="Null: no reminders.")
    max_notifications_per_hour: StrictInt | SkipJsonSchema[None] = Field(None, ge=1, le=1000)

    model_config = ConfigDict(extra="forbid")

    @field_validator(
        "offline",
        "stale",
        "battery_low",
        "firmware_update",
        "not_followed",
        "max_notifications_per_hour",
        mode="before",
    )
    @classmethod
    def _not_null(cls, v: Any) -> Any:
        return _present(v)


# ---------------------------------------------------------------- site settings


class PushDefaults(BaseModel):
    enabled: bool
    min_severity: Severity
    resolved: bool
    sticky_critical: bool


class DisplayDefaults(BaseModel):
    theme: Theme
    clock: Clock | None
    range_hours: RangeHours


class UserDefaults(BaseModel):
    push: PushDefaults
    display: DisplayDefaults


class Branding(BaseModel):
    description: str
    theme_color: str


class IconUrls(BaseModel):
    icon_192: str
    icon_512: str
    maskable_512: str
    apple_180: str


class SiteIconsOut(BaseModel):
    source: Literal["built-in", "uploaded"] = Field(
        description="`built-in` while the files the app ships are in force; `uploaded` once an "
        "admin has set icons (docs/specs/app-icons.md)."
    )
    urls: IconUrls = Field(description="Each icon's URL in force; readable without a session.")


# 512 KiB as standard base64 (docs/specs/app-icons.md, Behavior 3).
ICON_BASE64 = Annotated[StrictStr, Field(max_length=699_052)]


class SiteIconsIn(BaseModel):
    """The four app icons, each a PNG of its size in standard base64."""

    model_config = {"extra": "forbid"}
    icon_192: ICON_BASE64 = Field(description="192 by 192 pixels.")
    icon_512: ICON_BASE64 = Field(description="512 by 512 pixels.")
    maskable_512: ICON_BASE64 = Field(
        description="512 by 512 pixels, drawn to be cropped (purpose `maskable`)."
    )
    apple_180: ICON_BASE64 = Field(description="180 by 180 pixels, the Apple touch icon.")

    @field_validator("*")
    @classmethod
    def _base64(cls, v: str) -> str:
        try:
            base64.b64decode(v, validate=True)
        except binascii.Error:
            raise ValueError("must be standard base64") from None
        return v

    def decoded(self) -> dict[str, bytes]:
        return {name: base64.b64decode(v) for name, v in self.model_dump().items()}


class SiteValues(BaseModel):
    name: str
    timezone: str
    latitude: float | None = Field(
        description="Degrees north; null while the site has no location "
        "(docs/specs/scheduled-events.md)."
    )
    longitude: float | None = Field(description="Degrees east; null with latitude.")


class UnitsValues(BaseModel):
    temperature: Literal["celsius", "fahrenheit"]


class RetentionValues(BaseModel):
    raw_messages: str = Field(description="How long raw JSON payloads are kept, e.g. `30d`.")
    readings: str = Field(
        description="How long full-resolution readings are kept, e.g. `365d`; hourly averages "
        "are kept forever."
    )


class UnitsRetentionValues(BaseModel):
    units: UnitsValues
    retention: RetentionValues


class RetentionImpactOut(BaseModel):
    raw_messages: int = Field(description="Raw messages the next prune would delete.")
    readings: int = Field(description="Readings the next prune would delete.")


PERIOD_BOUNDS = {
    "raw_messages": (timedelta(days=1), timedelta(days=3650)),
    "readings": (timedelta(days=2), timedelta(days=3650)),
}


def check_period(key: str, v: str) -> str:
    """A retention period within its bounds, in `fmt_duration`'s form."""
    td = parse_duration(v)
    low, high = PERIOD_BOUNDS[key]
    if not low <= td <= high:
        raise ValueError(f"must be from {fmt_duration(low)} to {fmt_duration(high)}")
    return fmt_duration(td)


class SiteSettingsOut(BaseModel):
    user_defaults: UserDefaults = Field(
        description="The defaults for the preferences a user has not set themselves."
    )
    branding: Branding = Field(description="The installed app's description and theme color.")
    site: SiteValues = Field(
        description="The site's name, display time zone and location in force."
    )
    site_source: Literal["config", "database"] = Field(
        description="`config` while config/sensable.yaml sets the name, time zone and location; `database` "
        "once an admin has moved them into Sensable (`POST /site/import`)."
    )
    units: UnitsValues = Field(description="The site's display unit in force.")
    retention: RetentionValues = Field(description="How long stored data is kept.")
    units_retention_source: Literal["config", "database"] = Field(
        description="`config` while config/sensable.yaml sets the unit and retention; `database` "
        "once an admin has moved them into Sensable (`POST /site/units-retention/import`)."
    )
    icons: SiteIconsOut = Field(description="The app icons in force (docs/specs/app-icons.md).")


def _one_line(v: str | None) -> str | None:
    # Control, format (bidi and zero-width) and line or paragraph separator characters.
    if v is not None and any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in v):
        raise ValueError("must be one line of printable text")
    return v


class _Partial(BaseModel):
    """A patch: any subset of the keys, none of them null but those in ``nullable``."""

    model_config = {"extra": "forbid"}
    nullable: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def _no_null(cls, data: Any) -> Any:
        if isinstance(data, dict):
            bad = sorted(k for k, v in data.items() if v is None and k not in cls.nullable)
            if bad:
                raise ValueError(f"{', '.join(bad)} may not be null")
        return data


class PushDefaultsIn(_Partial):
    enabled: StrictBool | SkipJsonSchema[None] = None
    min_severity: Severity | SkipJsonSchema[None] = None
    resolved: StrictBool | SkipJsonSchema[None] = None
    sticky_critical: StrictBool | SkipJsonSchema[None] = None


class DisplayDefaultsIn(_Partial):
    nullable = frozenset({"clock"})
    theme: Theme | SkipJsonSchema[None] = None
    clock: Clock | None = Field(None, description="null follows the browser's locale.")
    range_hours: RangeHours | SkipJsonSchema[None] = None


class UserDefaultsIn(_Partial):
    push: PushDefaultsIn | SkipJsonSchema[None] = None
    display: DisplayDefaultsIn | SkipJsonSchema[None] = None


class BrandingIn(_Partial):
    description: str | SkipJsonSchema[None] = Field(
        None,
        min_length=1,
        max_length=200,
        description="Shown where the app is installed and in the public manifest.",
    )
    theme_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | SkipJsonSchema[None] = Field(
        None, description="`#rrggbb`, stored in lowercase."
    )

    @field_validator("description")
    @classmethod
    def _printable(cls, v: str | None) -> str | None:
        return _one_line(v)

    @field_validator("theme_color")
    @classmethod
    def _lower(cls, v: str | None) -> str | None:
        return v.lower() if v is not None else None


class SiteIn(_Partial):
    nullable: ClassVar[frozenset[str]] = frozenset({"latitude", "longitude"})

    name: str | SkipJsonSchema[None] = Field(
        None,
        min_length=1,
        max_length=100,
        description="Shown in the page title, the installed app and notifications.",
    )
    timezone: str | SkipJsonSchema[None] = Field(
        None,
        description="`UTC`, or a zone name such as `America/Chicago`, for every displayed time.",
    )
    latitude: Latitude | None = Field(
        None,
        description="Degrees north, -90 to 90; null clears it. Set with longitude, or where the "
        "site has one (docs/specs/scheduled-events.md).",
    )
    longitude: Longitude | None = Field(
        None, description="Degrees east, -180 to 180; null clears it. Set with latitude."
    )

    @field_validator("name")
    @classmethod
    def _printable(cls, v: str | None) -> str | None:
        return _one_line(v)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str | None) -> str | None:
        return check_timezone(v) if v is not None else None


class UnitsIn(_Partial):
    temperature: Literal["celsius", "fahrenheit"] | SkipJsonSchema[None] = Field(
        None, description="The display unit of every user who has not chosen their own."
    )


class RetentionIn(_Partial):
    raw_messages: str | SkipJsonSchema[None] = Field(
        None, description="A duration such as `30d`, from 1 day to 3650 days."
    )
    readings: str | SkipJsonSchema[None] = Field(
        None, description="A duration such as `365d`, from 2 days to 3650 days."
    )

    @field_validator("raw_messages")
    @classmethod
    def _raw_messages(cls, v: str | None) -> str | None:
        return check_period("raw_messages", v) if v is not None else None

    @field_validator("readings")
    @classmethod
    def _readings(cls, v: str | None) -> str | None:
        return check_period("readings", v) if v is not None else None


class SiteSettingsIn(_Partial):
    user_defaults: UserDefaultsIn | SkipJsonSchema[None] = None
    branding: BrandingIn | SkipJsonSchema[None] = None
    site: SiteIn | SkipJsonSchema[None] = Field(
        None, description="409 until `POST /site/import` has moved them into Sensable."
    )
    units: UnitsIn | SkipJsonSchema[None] = Field(
        None, description="409 until `POST /site/units-retention/import`."
    )
    retention: RetentionIn | SkipJsonSchema[None] = Field(
        None,
        description="409 until `POST /site/units-retention/import`. A shorter period deletes "
        "data at the next prune, within 10 minutes.",
    )


# ---------------------------------------------------------------- users (docs/specs/users-in-zbui.md)
class UserOut(BaseModel):
    email: str
    role: Literal["viewer", "operator", "admin"]
    added_by: str | None = Field(description="Who added the user in Sensable; null for the file's.")
    added_at: datetime | None
    changed_by: str | None = Field(description="Who last changed the role; null when never.")
    changed_at: datetime | None


class UsersOut(BaseModel):
    source: Literal["config", "database"] | None
    list_written: bool = Field(
        description="False while the list for the sign-in proxy could not be written."
    )
    users: list[UserOut] = Field(description="The file's admins first, then by email.")


class UserCopied(BaseModel):
    email: str
    role: Literal["viewer", "operator"]


class UsersImportOut(BaseModel):
    users: list[UserCopied] = Field(description="The file's users without admin, copied.")
    admins: int = Field(description="The file's admins, who stay in the file.")


class UserIn(BaseModel):
    email: StrictStr = Field(description="An address alone; stored lowercased.")
    role: Literal["viewer", "operator"]

    model_config = ConfigDict(extra="forbid")


class UserRoleIn(BaseModel):
    role: Literal["viewer", "operator"]

    model_config = ConfigDict(extra="forbid")
