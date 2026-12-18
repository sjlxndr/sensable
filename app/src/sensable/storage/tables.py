# SPDX-License-Identifier: Apache-2.0
"""Schema (SQLAlchemy Core). Portable across SQLite and PostgreSQL/TimescaleDB."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    TypeDecorator,
)
from sqlalchemy.dialects.postgresql import JSONB


class UTCDateTime(TypeDecorator[datetime]):
    """Always UTC-aware in Python; ``timestamptz`` on Postgres, naive-UTC text on SQLite."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware UTC")
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


JSONType = JSON().with_variant(JSONB(), "postgresql")
# For a column that may hold no value: Python None is written as SQL NULL, not JSON null.
NullableJSONType = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "pk": "pk_%(table_name)s",
    }
)

devices = Table(
    "devices",
    metadata,
    # zigbee:<IEEE address>, or zigbee:unknown-<hash> for messages seen before the catalog.
    Column("id", String(64), primary_key=True),
    Column("friendly_name", String(255), nullable=False, index=True),
    Column("type", String(32)),
    Column("model", String(255)),
    Column("vendor", String(255)),
    Column("description", Text),
    Column("power_source", String(64)),
    Column("properties", JSONType, nullable=False, default=dict),
    Column("availability", String(16)),
    Column("availability_at", UTCDateTime()),
    Column("last_seen", UTCDateTime()),
    Column("last_state", JSONType),
    Column("in_catalog", Boolean, nullable=False, default=False),
    Column("created_at", UTCDateTime(), nullable=False),
    # The transport that last sent an event for the device (docs/specs/transports.md).
    Column("transport", String(32), nullable=False),
)

messages = Table(
    "messages",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("device_id", String(64), nullable=False),
    Column("ts", UTCDateTime(), nullable=False),
    Column("payload", JSONType, nullable=False),
    Index("ix_messages_device_ts", "device_id", "ts"),
)

# No primary key: lets TimescaleDB turn this into a hypertable partitioned on ts.
readings = Table(
    "readings",
    metadata,
    Column("device_id", String(64), nullable=False),
    Column("property", String(128), nullable=False),
    Column("ts", UTCDateTime(), nullable=False),
    Column("value", Float, nullable=False),
    Index("ix_readings_device_prop_ts", "device_id", "property", "ts"),
)

readings_hourly = Table(
    "readings_hourly",
    metadata,
    Column("device_id", String(64), primary_key=True),
    Column("property", String(128), primary_key=True),
    Column("bucket", UTCDateTime(), primary_key=True),
    Column("min", Float, nullable=False),
    Column("max", Float, nullable=False),
    Column("sum", Float, nullable=False),
    Column("count", Integer, nullable=False),
)

kv = Table(
    "kv",
    metadata,
    Column("key", String(128), primary_key=True),
    Column("value", JSONType),
)

alert_state = Table(
    "alert_state",
    metadata,
    Column("key", String(255), primary_key=True),  # "<rule_id>|<device_id>"
    Column("rule_id", String(128), nullable=False),
    Column("device_id", String(64), nullable=False),
    Column("state", String(16), nullable=False),  # ok | pending | firing
    Column("since", UTCDateTime(), nullable=False),
    Column("value", Float),
    Column("last_notified_at", UTCDateTime()),
    Column("severity", String(16)),  # the alert's level; null before 0009
    Column("peak", String(16)),  # the highest level it reached while firing
    Column("acked_by", String(320)),  # who acknowledged the firing alert; null before 0010
    Column("acked_at", UTCDateTime()),
    Column("acked_until", UTCDateTime()),  # null: until it clears
)

alert_rules = Table(
    "alert_rules",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("spec", JSONType, nullable=False),
)

# A device's own alert settings (docs/specs/alerts-per-device.md): whether its alerts are off,
# and its overrides keyed by rule id. A row with neither is deleted.
device_alerts = Table(
    "device_alerts",
    metadata,
    Column("device_id", String(64), primary_key=True),
    Column("off", Boolean, nullable=False),
    Column("overrides", JSONType, nullable=False),
)

alert_events = Table(
    "alert_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", UTCDateTime(), nullable=False, index=True),
    Column("rule_id", String(128), nullable=False),
    Column("device_id", String(64), nullable=False),
    Column("kind", String(16), nullable=False),  # fired | escalated | eased | resolved | reminder
    Column("severity", String(16), nullable=False),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("value", Float),
)

users = Table(
    "users",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("email", String(320), nullable=False, unique=True),
    Column("subject", String(255)),
    Column("prefs", JSONType, nullable=False, default=dict),
    Column("created_at", UTCDateTime(), nullable=False),
    Column("last_seen_at", UTCDateTime()),
)

push_subscriptions = Table(
    "push_subscriptions",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("user_id", String(36), nullable=False, index=True),
    Column("endpoint", Text, nullable=False, unique=True),
    Column("p256dh", String(255), nullable=False),
    Column("auth", String(255), nullable=False),
    Column("user_agent", String(512)),
    Column("created_at", UTCDateTime(), nullable=False),
    Column("last_success_at", UTCDateTime()),
)

# Locations once an admin has moved them from the config to the database (ADR-0017). No foreign
# keys: Storage keeps the two tables consistent inside its transactions.
locations = Table(
    "locations",
    metadata,
    Column("id", String(63), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("parent", String(63)),
    Column("position", Integer, nullable=False),
)

device_locations = Table(
    "device_locations",
    metadata,
    Column("device_id", String(64), primary_key=True),
    Column("location_id", String(63), nullable=False),
)

# Per-device settings once an admin has moved them from the config to the database
# (docs/specs/device-settings.md), keyed by device ID.
device_settings = Table(
    "device_settings",
    metadata,
    Column("device_id", String(64), primary_key=True),
    Column("hidden", Boolean, nullable=False),
    Column("stale_after_seconds", Integer),
    Column("designation", NullableJSONType),
    # Null: the card's automatic choice; else property names in the card's order.
    Column("card_properties", NullableJSONType),
    # Null: the name its transport reports is shown.
    Column("label", String(60)),
)

# Panels under the same switch as device_settings (docs/specs/location-panels.md). No foreign
# key on location_id, so a panel can outlive its location; null puts it on the home page
# (docs/specs/home-panels.md); position orders a location's panels, or the home page's.
panels = Table(
    "panels",
    metadata,
    Column("id", String(63), primary_key=True),
    Column("kind", String(63), nullable=False),
    Column("location_id", String(63), nullable=True),
    Column("position", Integer, nullable=False),
    Column("title", String(255), nullable=False),
    Column("settings", JSONType, nullable=False),
)

# Viewers and operators managed in Sensable (docs/specs/users-in-zbui.md); admins stay in the file.
user_roles = Table(
    "user_roles",
    metadata,
    Column("email", String(254), primary_key=True),
    Column("role", String(16), nullable=False),
    Column("added_by", String(320), nullable=False),
    Column("added_at", UTCDateTime(), nullable=False),
    Column("changed_by", String(320), nullable=True),
    Column("changed_at", UTCDateTime(), nullable=True),
)

audit_log = Table(
    "audit_log",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", UTCDateTime(), nullable=False, index=True),
    Column("actor", String(320), nullable=False),
    Column("action", String(64), nullable=False),
    Column("target", String(255)),
    Column("detail", JSONType),
)

# Each device's latest request per remote setting (docs/specs/remote-settings.md).
remote_settings = Table(
    "remote_settings",
    metadata,
    Column("device_id", String(64), primary_key=True),
    Column("key", String(128), primary_key=True),
    Column("id", String(36), nullable=False),
    Column("value", JSONType, nullable=False),
    # pending | applied | not_confirmed | replaced | cancelled | failed
    Column("status", String(16), nullable=False),
    Column("made_at", UTCDateTime(), nullable=False),
    Column("sends", Integer, nullable=False),
    Column("last_sent", UTCDateTime(), nullable=True),
    Column("ended_at", UTCDateTime(), nullable=True),
)

# Device kinds an admin makes in Sensable (docs/specs/designation-kinds.md).
device_kinds = Table(
    "device_kinds",
    metadata,
    Column("id", String(63), primary_key=True),
    Column("name", String(40), nullable=False),
)

# An admin's override of one property's spec, the fields it names (docs/specs/transports.md).
property_overrides = Table(
    "property_overrides",
    metadata,
    Column("device_id", String(64), primary_key=True),
    Column("property", String(128), primary_key=True),
    Column("fields", JSONType, nullable=False),
    Column("updated_at", UTCDateTime(), nullable=False),
)

# Rules that set a device's on/off property from sensor readings (docs/specs/automations.md).
automation_outputs = Table(
    "automation_outputs",
    metadata,
    Column("device_id", String(64), primary_key=True),
    Column("property", String(128), primary_key=True),
    Column("winner", String(3), nullable=False),  # on | off
    Column("fallback", String(3), nullable=False),  # on | off
    Column("pause_for", Integer, nullable=False),  # seconds
    Column("paused_until", UTCDateTime(), nullable=True),
    # docs/specs/scheduled-events.md: how far its events have been taken, and the value the
    # last occurrence set while it is still wanted.
    Column("events_through", UTCDateTime(), nullable=True),
    Column("scheduled", String(3), nullable=True),  # on | off
    Column("scheduled_at", UTCDateTime(), nullable=True),
)

automation_rules = Table(
    "automation_rules",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("device_id", String(64), nullable=False),
    Column("property", String(128), nullable=False),
    Column("position", Integer, nullable=False),
    Column("sensor_id", String(64), nullable=False),
    Column("sensor_property", String(128), nullable=False),
    Column("op", String(5), nullable=False),  # below | above
    Column("value", Float, nullable=False),
    Column("hold", Integer, nullable=False),  # seconds
    Column("set", String(3), nullable=False),  # on | off
    ForeignKeyConstraint(
        ["device_id", "property"],
        ["automation_outputs.device_id", "automation_outputs.property"],
        ondelete="CASCADE",
    ),
    # Ids are never reused, so a saved rule set never takes a deleted rule's id.
    sqlite_autoincrement=True,
)

# An output's scheduled events (docs/specs/scheduled-events.md).
automation_events = Table(
    "automation_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("device_id", String(64), nullable=False),
    Column("property", String(128), nullable=False),
    Column("position", Integer, nullable=False),
    Column("at", String(7), nullable=False),  # time | sunrise | sunset
    Column("time", String(5), nullable=True),  # HH:MM, for `time`
    Column("offset", Integer, nullable=False),  # minutes
    Column("days", String(27), nullable=False),  # comma-separated, mon to sun
    Column("set", String(3), nullable=False),  # on | off
    ForeignKeyConstraint(
        ["device_id", "property"],
        ["automation_outputs.device_id", "automation_outputs.property"],
        ondelete="CASCADE",
    ),
    sqlite_autoincrement=True,
)

# The admin-set app icons by name (docs/specs/app-icons.md); none stored means the built-in set.
site_icons = Table(
    "site_icons",
    metadata,
    Column("name", String(16), primary_key=True),
    Column("png", LargeBinary, nullable=False),
)
