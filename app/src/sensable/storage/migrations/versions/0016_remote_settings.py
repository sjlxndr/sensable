# SPDX-License-Identifier: Apache-2.0
"""Requests to change settings on remote devices (docs/specs/remote-settings.md).

One row per device and setting key, holding its latest request.

Revision ID: 0016
Revises: 0015
"""

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import JSONType, UTCDateTime

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "remote_settings",
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("value", JSONType, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("made_at", UTCDateTime(), nullable=False),
        sa.Column("sends", sa.Integer(), nullable=False),
        sa.Column("last_sent", UTCDateTime(), nullable=True),
        sa.Column("ended_at", UTCDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("device_id", "key", name="pk_remote_settings"),
    )


def downgrade() -> None:
    op.drop_table("remote_settings")
