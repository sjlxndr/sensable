# SPDX-License-Identifier: Apache-2.0
"""Namespaced device IDs (docs/specs/transports.md, Phase 1).

Every stored device ID gains the `zigbee:` prefix, and `devices.transport` names the transport
that owns the device. History (`audit_log.detail`, `alert_events.body`) is left as written.
Like the earlier migrations, this names the panel kind whose settings hold device IDs, the chart.

Revision ID: 0018
Revises: 0017
"""

from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import JSONType

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

PREFIX = "zigbee:"
BARE = re.compile(r"^(0x[0-9a-f]{16}|unknown-[0-9a-f]{16})$")
NAMESPACED = re.compile(r"^zigbee:(0x[0-9a-f]{16}|unknown-[0-9a-f]{16})$")

# (table, column) holding a device ID, besides devices.id, the alert keys and the automations.
COLUMNS = (
    ("messages", "device_id"),
    ("readings", "device_id"),
    ("readings_hourly", "device_id"),
    ("alert_events", "device_id"),
    ("device_alerts", "device_id"),
    ("device_locations", "device_id"),
    ("device_settings", "device_id"),
    ("remote_settings", "device_id"),
)
# Audit actions whose whole target is a device ID.
DEVICE_TARGET = ("device.%", "remote_setting.set", "automation.%", "bridge.permit_join")
# Audit actions whose target is "<rule_id>|<device_id>", and "<device_id>|<rule_id>".
RULE_FIRST = ("alert.ack", "alert.unack")
DEVICE_FIRST = ("alert_override.set", "alert_override.delete")


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("transport", sa.String(32), nullable=False, server_default="zigbee2mqtt"),
    )
    with op.batch_alter_table("devices") as b:
        b.alter_column("transport", server_default=None)
    _rewrite(lambda col: sa.literal(PREFIX) + col, lambda v: PREFIX + v, _add)


def downgrade() -> None:
    _rewrite(lambda col: sa.func.substr(col, len(PREFIX) + 1), lambda v: v[len(PREFIX) :], _strip)
    with op.batch_alter_table("devices") as b:
        b.drop_column("transport")


def _add(ref: Any) -> Any:
    return PREFIX + ref if isinstance(ref, str) and BARE.match(ref) else ref


def _strip(ref: Any) -> Any:
    return ref.removeprefix(PREFIX) if isinstance(ref, str) and NAMESPACED.match(ref) else ref


def _rewrite(sql: Any, value: Any, ref: Any) -> None:
    """Rewrite every stored device ID: ``sql`` maps a column, ``value`` one column value, and
    ``ref`` a reference that may be a friendly name rather than an ID."""
    conn = op.get_bind()
    compressed = _decompress_readings(conn)

    def col_update(table: str, *cols: str) -> None:
        t = sa.table(table, *(sa.column(c) for c in cols))
        conn.execute(sa.update(t).values({c: sql(t.c[c]) for c in cols}))

    col_update("devices", "id")
    for table, column in COLUMNS:
        col_update(table, column)

    # The key is "<rule_id>|<device_id>"; the right-hand sides read the row as it was.
    st = sa.table("alert_state", sa.column("key"), sa.column("rule_id"), sa.column("device_id"))
    conn.execute(
        sa.update(st).values(
            device_id=sql(st.c.device_id),
            key=st.c.rule_id + sa.literal("|") + sql(st.c.device_id),
        )
    )

    # A rule belongs to its output by a foreign key: copy the outputs under the new IDs, move
    # the rules over, then delete the old outputs, which now have no rules.
    outs = sa.table(
        "automation_outputs",
        *(
            sa.column(c)
            for c in ("device_id", "property", "winner", "fallback", "pause_for", "paused_until")
        ),
    )
    old = [r._mapping for r in conn.execute(sa.select(outs))]
    if old:
        conn.execute(sa.insert(outs), [{**r, "device_id": value(r["device_id"])} for r in old])
        rules = sa.table(
            "automation_rules", sa.column("id"), sa.column("device_id"), sa.column("sensor_id")
        )
        conn.execute(sa.update(rules).values(device_id=sql(rules.c.device_id)))
        conn.execute(sa.delete(outs).where(outs.c.device_id.in_({r["device_id"] for r in old})))
        # The API kept a sensor named by friendly name as written, so it is a reference.
        for rule_id, sensor in conn.execute(sa.select(rules.c.id, rules.c.sensor_id)).all():
            if ref(sensor) != sensor:
                conn.execute(
                    sa.update(rules).where(rules.c.id == rule_id).values(sensor_id=ref(sensor))
                )

    audit = sa.table("audit_log", sa.column("id"), sa.column("action"), sa.column("target"))
    picked = sa.or_(
        *(audit.c.action.like(a) for a in DEVICE_TARGET),
        audit.c.action.in_(RULE_FIRST + DEVICE_FIRST),
    )
    for row_id, action, target in conn.execute(
        sa.select(audit.c.id, audit.c.action, audit.c.target).where(
            picked, audit.c.target.is_not(None)
        )
    ):
        moved = _target(action, target, ref)
        if moved != target:
            conn.execute(sa.update(audit).where(audit.c.id == row_id).values(target=moved))

    panels = sa.table("panels", sa.column("id"), sa.column("kind"), sa.column("settings", JSONType))
    for pid, settings in conn.execute(
        sa.select(panels.c.id, panels.c.settings).where(panels.c.kind == "chart")
    ):
        chart = {
            **settings,
            "lines": [{**ln, "device": ref(ln.get("device"))} for ln in settings.get("lines", [])],
            "shade": [ref(s) for s in settings.get("shade", [])],
        }
        conn.execute(sa.update(panels).where(panels.c.id == pid).values(settings=chart))

    rules_t = sa.table("alert_rules", sa.column("id"), sa.column("spec", JSONType))
    for rid, spec in conn.execute(sa.select(rules_t.c.id, rules_t.c.spec)):
        if spec.get("device") is not None:
            rule = {**spec, "device": ref(spec["device"])}
            conn.execute(sa.update(rules_t).where(rules_t.c.id == rid).values(spec=rule))

    for chunk in compressed:
        conn.execute(sa.text("SELECT compress_chunk(CAST(:c AS regclass))"), {"c": chunk})


def _target(action: str, target: str, ref: Any) -> str:
    if action in RULE_FIRST:
        rule, sep, device = target.rpartition("|")
        return f"{rule}{sep}{ref(device)}" if sep else target
    if action in DEVICE_FIRST:
        device, sep, rule = target.partition("|")
        return f"{ref(device)}{sep}{rule}" if sep else target
    return str(ref(target))


def _decompress_readings(conn: sa.Connection) -> list[str]:
    """On TimescaleDB, decompress every compressed chunk of `readings` so its rows can be
    rewritten; returns them, to compress again."""
    if conn.dialect.name != "postgresql" or not conn.scalar(
        sa.text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
    ):
        return []
    chunks = list(
        conn.scalars(
            sa.text(
                "SELECT format('%I.%I', chunk_schema, chunk_name)"
                " FROM timescaledb_information.chunks"
                " WHERE hypertable_name = 'readings' AND is_compressed"
            )
        )
    )
    for chunk in chunks:
        conn.execute(sa.text("SELECT decompress_chunk(CAST(:c AS regclass))"), {"c": chunk})
    return chunks
