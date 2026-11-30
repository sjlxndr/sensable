# SPDX-License-Identifier: Apache-2.0
"""API models. Timestamps are RFC 3339 UTC; values are SI/metric as reported by Zigbee2MQTT."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, StrictFloat, StrictInt

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = Field(None, description="Pass as `cursor` to get the next page.")


class LocationOut(BaseModel):
    id: str
    name: str
    parent: str | None = None


class BridgeOut(BaseModel):
    state: str | None
    version: str | None = None
    coordinator: str | None = None
    channel: int | None = None
    permit_join: bool | None = None
    permit_join_end: datetime | None = Field(
        None, description="When Zigbee2MQTT closes permit join; null while it is closed."
    )
    mqtt_connected: bool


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
        "matches no device in the device list, or is the IEEE key of a device whose friendly-name "
        "key wins; and `panels.<id>.settings.device` for a panel whose device matches none."
    )
    unresolved_optional: list[str] = Field(
        description="`panels.<id>.settings.compare.device` for a panel whose compare device "
        "matches no device in the list or is hidden; it is copied without the compare series."
    )
    invalid: list[str] = Field(
        description="Config paths zbui would refuse, each with the reason. The switch answers "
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


class DeviceSettingsOut(BaseModel):
    hidden: bool
    stale_after: str | None = Field(description="Null when the site default applies.")


class HiddenDeviceOut(BaseModel):
    id: str
    label: str


class CyclesCompareIn(_Forbid):
    device: str = Field(description="IEEE address of a visible device in the device list.")
    property: str = Field(description="A numeric property of that device.")


class CyclesSettingsIn(_Forbid):
    device: str = Field(description="IEEE address of a visible device in the device list.")
    property: str = Field(description="A numeric or binary property of the device.")
    above: float = Field(0.0, description="A reading strictly above this counts as on.")
    compare: CyclesCompareIn | None = Field(None, description="Omit for no compare series.")


class PanelIn(_Forbid):
    kind: Literal["cycles"]
    location_id: str = Field(description="An existing location.")
    title: str = Field(description="Trimmed; 1 to 60 characters with no control characters.")
    settings: CyclesSettingsIn


class PanelPutIn(_Forbid):
    location_id: str = Field(description="An existing location; a new one moves it to the end.")
    title: str = Field(description="Trimmed; 1 to 60 characters with no control characters.")
    settings: CyclesSettingsIn


class PanelOrderIn(_Forbid):
    ids: list[str] = Field(
        description="Every panel id of the location exactly once, in the new order."
    )


class DeviceLocationIn(BaseModel):
    location: str | None = Field(description="Location id, or null for none.")


class SiteOut(BaseModel):
    name: str
    timezone: str
    units: dict[str, str]
    features: dict[str, bool]
    locations: list[LocationOut]
    locations_source: Literal["config", "database"] = Field(
        description="`config` while config/zbui.yaml sets locations; `database` once an admin "
        "has moved them into zbui (ADR-0017)."
    )
    device_settings_source: Literal["config", "database"] = Field(
        description="`config` while config/zbui.yaml sets hidden, stale_after and panels; "
        "`database` once an admin has moved them into zbui (docs/specs/device-settings.md)."
    )
    stale_after_default: str | None = Field(
        description="`alerts.defaults.stale_after`; null when the site has no default, so only "
        "devices with their own stale-after raise stale alerts."
    )
    bridge: BridgeOut
    version: str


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
        description="Computed by zbui from other properties (docs/specs/derived-humidity.md).",
    )


class CompareOut(BaseModel):
    device_id: str
    property: str


class CyclesCompareOut(BaseModel):
    device: str
    property: str


class CyclesSettingsOut(BaseModel):
    device: str = Field(
        description="IEEE address; as written in config/zbui.yaml when it names no known device."
    )
    property: str
    above: float
    compare: CyclesCompareOut | None = Field(
        description="Null when no compare series is set or its device is unavailable."
    )


class PanelOut(BaseModel):
    kind: Literal["cycles"]
    id: str
    location_id: str
    title: str
    available: bool = Field(
        description="Whether the panel's device is in the device list and not hidden."
    )
    placed: bool = Field(description="Whether `location_id` names a location that exists.")
    settings: CyclesSettingsOut | None = Field(
        description="Null for an unavailable panel unless the reader is an admin."
    )


class CyclesSummaryOut(BaseModel):
    kind: Literal["cycles"]
    on: bool | None = Field(
        description="Whether the latest reading counts as on; null when there is none within "
        "the device's stale-after (its own, else the site default, else 7 days)."
    )
    since: datetime | None = Field(
        description="Start of the current on or off period; null when it has not changed in the "
        "last 7 days or `on` is null."
    )
    today_starts: int = Field(description="Cycles started today, in the site timezone.")
    today_on_seconds: float = Field(description="Time on today, in the site timezone.")


class DeviceOut(BaseModel):
    id: str = Field(description="IEEE address, or `unknown-<hash>` before Zigbee2MQTT lists it.")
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


class IntervalOut(BaseModel):
    start: datetime
    end: datetime
    ongoing: bool = Field(
        description="Still on now; `end` is then `to` or now, whichever is earlier."
    )


class CyclesOut(BaseModel):
    device_id: str
    panel_id: str
    property: str
    above: float
    from_: datetime = Field(alias="from")
    to: datetime
    starts: int = Field(description="Cycles that started in the window.")
    completed: int = Field(description="Of those, the ones that have ended.")
    avg_on_seconds: float | None = Field(
        description="Mean full length of the completed cycles; null when there are none."
    )
    on_seconds: float = Field(description="Time on inside the window, clipped to now.")
    intervals: list[IntervalOut] | None = Field(
        None, description="On-periods clipped to the window; present only with `intervals=true`."
    )

    model_config = {"populate_by_name": True}


class CompareSeriesOut(CompareOut):
    unit: str | None


class DailyCyclesItemOut(BaseModel):
    date: str = Field(description="Local calendar day in the site timezone, YYYY-MM-DD.")
    starts: int
    completed: int
    avg_on_seconds: float | None
    on_seconds: float
    compare_min: float | None
    compare_avg: float | None = Field(description="Weighted by reading count.")
    compare_max: float | None


class DailyCyclesOut(BaseModel):
    device_id: str
    panel_id: str
    property: str
    timezone: str
    compare: CompareSeriesOut | None
    items: list[DailyCyclesItemOut] = Field(description="One per day, oldest first.")


class MessageOut(BaseModel):
    id: int
    ts: datetime
    payload: dict[str, Any]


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


class AlertEventOut(BaseModel):
    id: int
    ts: datetime
    rule_id: str
    device_id: str
    kind: Literal["fired", "resolved", "reminder"]
    severity: str
    title: str
    body: str
    value: float | None


class DeviceNameOut(BaseModel):
    name: str = Field(description="Zigbee2MQTT friendly name.")
    name_refs: list[str] = Field(
        description="Config paths naming the device by this friendly name; a rename leaves them "
        "matching nothing."
    )
    id_label: str | None = Field(
        description="`devices.<IEEE address>.label`, which zbui shows for the device after a "
        "rename."
    )


class RenameIn(BaseModel):
    name: str = Field(description="New friendly name; leading and trailing whitespace is trimmed.")


class RenameOut(BaseModel):
    from_: str = Field(serialization_alias="from", description="Friendly name before the rename.")
    to: str


class CommandIn(BaseModel):
    property: str = Field(description="A writable property from the device's exposes.")
    value: Any


class CommandOut(BaseModel):
    status: Literal["sent"]
    topic: str
    payload: dict[str, Any]


class PermitJoinIn(BaseModel):
    time: int = Field(ge=1, le=254, description="Seconds to keep joining open.")
    device: str | None = Field(
        None, description="Id or friendly name of a router to join through; default: any."
    )


class PermitJoinOut(BaseModel):
    time: int
    device: str | None = Field(description="Id of the router joining is open through.")


class PushPrefs(BaseModel):
    enabled: bool = True
    min_severity: Literal["info", "warning", "critical"] = "warning"
    resolved: bool = True
    muted_rules: list[str] = Field(default_factory=list, max_length=200)
    muted_locations: list[str] = Field(default_factory=list, max_length=200)


class PrefsIn(BaseModel):
    units: Literal["celsius", "fahrenheit"] | None = None
    push: PushPrefs = Field(default_factory=PushPrefs)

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
