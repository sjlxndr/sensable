# SPDX-License-Identifier: Apache-2.0
"""Locations managed from the UI (ADR-0017).

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "locations",
        sa.Column("id", sa.String(length=63), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("parent", sa.String(length=63), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_locations")),
    )
    op.create_table(
        "device_locations",
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("location_id", sa.String(length=63), nullable=False),
        sa.PrimaryKeyConstraint("device_id", name=op.f("pk_device_locations")),
    )


def downgrade() -> None:
    op.drop_table("device_locations")
    op.drop_table("locations")
