# SPDX-License-Identifier: Apache-2.0
"""Panels on locations, in their own table (docs/specs/location-panels.md).

Drops ``device_settings.panels`` without copying it: only development and test databases can
hold stored panels from 0004.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "panels",
        sa.Column("id", sa.String(length=63), nullable=False),
        sa.Column("kind", sa.String(length=63), nullable=False),
        sa.Column("location_id", sa.String(length=63), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("settings", JSON, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_panels")),
    )
    with op.batch_alter_table("device_settings") as batch:
        batch.drop_column("panels")


def downgrade() -> None:
    op.drop_table("panels")
    with op.batch_alter_table("device_settings") as batch:
        batch.add_column(sa.Column("panels", JSON, nullable=False, server_default=sa.text("'[]'")))
