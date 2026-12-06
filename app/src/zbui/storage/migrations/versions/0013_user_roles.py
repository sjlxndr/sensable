# SPDX-License-Identifier: Apache-2.0
"""Viewers and operators managed in zbui (docs/specs/users-in-zbui.md).

`user_roles` holds each user added in zbui with their role and who added and last changed them.
The downgrade drops it and the `users.source` row, so users come from config/zbui.yaml again.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

from zbui.storage.tables import UTCDateTime

revision = "0013"
down_revision = "0012"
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
