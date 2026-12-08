# SPDX-License-Identifier: Apache-2.0
"""Viewers and operators managed in Sensable (docs/specs/users-in-zbui.md).

`user_roles` holds each user added in Sensable with their role and who added and last changed them.
The downgrade drops it and the `users.source` row, so users come from config/sensable.yaml again.

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import UTCDateTime

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_roles",
        sa.Column("email", sa.String(254), primary_key=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("added_by", sa.String(320), nullable=False),
        sa.Column("added_at", UTCDateTime(), nullable=False),
        sa.Column("changed_by", sa.String(320), nullable=True),
        sa.Column("changed_at", UTCDateTime(), nullable=True),
    )


def downgrade() -> None:
    op.execute("DELETE FROM kv WHERE key = 'users.source'")
    op.drop_table("user_roles")
