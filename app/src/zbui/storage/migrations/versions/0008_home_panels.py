# SPDX-License-Identifier: Apache-2.0
"""Panels with no location, shown at the top of the home page (docs/specs/home-panels.md).

The downgrade deletes those panels, which the older code cannot show; they do not come back.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

panels = sa.table("panels", sa.column("location_id", sa.String()))


def upgrade() -> None:
    with op.batch_alter_table("panels") as batch:
        batch.alter_column("location_id", existing_type=sa.String(63), nullable=True)


def downgrade() -> None:
    op.execute(panels.delete().where(panels.c.location_id.is_(None)))
    with op.batch_alter_table("panels") as batch:
        batch.alter_column("location_id", existing_type=sa.String(63), nullable=False)
