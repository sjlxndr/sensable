# SPDX-License-Identifier: Apache-2.0
"""Admin-set app icons (docs/specs/app-icons.md). Adds a table only (ADR-0032).

Revision ID: 0022
Revises: 0021
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "site_icons",
        sa.Column("name", sa.String(16), nullable=False),
        sa.Column("png", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("name", name="pk_site_icons"),
    )


def downgrade() -> None:
    op.drop_table("site_icons")
