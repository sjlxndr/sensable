# SPDX-License-Identifier: Apache-2.0
"""Rules that set a device's on/off property from sensor readings (docs/specs/automations.md).

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import UTCDateTime

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "automation_outputs",
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("property", sa.String(128), nullable=False),
        sa.Column("winner", sa.String(3), nullable=False),
        sa.Column("fallback", sa.String(3), nullable=False),
        sa.Column("pause_for", sa.Integer(), nullable=False),
        sa.Column("paused_until", UTCDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("device_id", "property", name="pk_automation_outputs"),
    )
    op.create_table(
        "automation_rules",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("property", sa.String(128), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("sensor_id", sa.String(64), nullable=False),
        sa.Column("sensor_property", sa.String(128), nullable=False),
        sa.Column("op", sa.String(5), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("hold", sa.Integer(), nullable=False),
        sa.Column("set", sa.String(3), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_automation_rules"),
        sa.ForeignKeyConstraint(
            ["device_id", "property"],
            ["automation_outputs.device_id", "automation_outputs.property"],
            name="fk_automation_rules_output",
            ondelete="CASCADE",
        ),
        sqlite_autoincrement=True,
    )


def downgrade() -> None:
    op.drop_table("automation_rules")
    op.drop_table("automation_outputs")
