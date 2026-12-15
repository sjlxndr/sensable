# SPDX-License-Identifier: Apache-2.0
"""Device kinds an admin makes in Sensable (docs/specs/designation-kinds.md). Adds a table only.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_kinds",
        sa.Column("id", sa.String(63), nullable=False),
        sa.Column("name", sa.String(40), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_device_kinds"),
    )


def downgrade() -> None:
    op.drop_table("device_kinds")
