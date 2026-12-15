# SPDX-License-Identifier: Apache-2.0
"""Scheduled events for automation outputs (docs/specs/scheduled-events.md). Adds a table and
three nullable columns only (ADR-0032).

Revision ID: 0021
Revises: 0020
"""

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import UTCDateTime

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

COLUMNS = ("events_through", "scheduled", "scheduled_at")


def upgrade() -> None:
    op.create_table(
        "automation_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("property", sa.String(128), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("at", sa.String(7), nullable=False),
        sa.Column("time", sa.String(5), nullable=True),
        sa.Column("offset", sa.Integer(), nullable=False),
        sa.Column("days", sa.String(27), nullable=False),
        sa.Column("set", sa.String(3), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_automation_events"),
        sa.ForeignKeyConstraint(
            ["device_id", "property"],
            ["automation_outputs.device_id", "automation_outputs.property"],
            name="fk_automation_events_output",
            ondelete="CASCADE",
        ),
        sqlite_autoincrement=True,
    )
    op.add_column("automation_outputs", sa.Column("events_through", UTCDateTime(), nullable=True))
    op.add_column("automation_outputs", sa.Column("scheduled", sa.String(3), nullable=True))
    op.add_column("automation_outputs", sa.Column("scheduled_at", UTCDateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("automation_outputs") as batch:
        for name in COLUMNS:
            batch.drop_column(name)
    op.drop_table("automation_events")
