# SPDX-License-Identifier: Apache-2.0
"""Designations on devices, and chart panels in place of cycles panels
(docs/specs/chart-panel.md).

The upgrade deletes cycles panels, which no designation backs; the downgrade deletes chart
panels, which the older code cannot read. Neither brings the deleted panels back.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
panels = sa.table("panels", sa.column("kind", sa.String()))


def upgrade() -> None:
    with op.batch_alter_table("device_settings") as batch:
        batch.add_column(sa.Column("designation", JSON, nullable=True))
    op.execute(panels.delete().where(panels.c.kind == "cycles"))


def downgrade() -> None:
    op.execute(panels.delete().where(panels.c.kind == "chart"))
    with op.batch_alter_table("device_settings") as batch:
        batch.drop_column("designation")
