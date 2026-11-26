# SPDX-License-Identifier: Apache-2.0
"""API models. Timestamps are RFC 3339 UTC; values are SI/metric as reported by Zigbee2MQTT."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl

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
    mqtt_connected: bool


class SiteOut(BaseModel):
    name: str
    timezone: str
    units: dict[str, str]
    features: dict[str, bool]
    locations: list[LocationOut]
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
    state: dict[str, Any] = Field(description="Latest merged payload as published by Z2M.")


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


class CommandIn(BaseModel):
    property: str = Field(description="A writable property from the device's exposes.")
    value: Any


class CommandOut(BaseModel):
    status: Literal["sent"]
    topic: str
    payload: dict[str, Any]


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
