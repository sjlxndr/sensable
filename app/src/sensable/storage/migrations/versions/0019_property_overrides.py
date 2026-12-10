# SPDX-License-Identifier: Apache-2.0
"""An admin's per-device, per-property overrides (docs/specs/transports.md, phase 2b).

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import JSONType, UTCDateTime

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "property_overrides",
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("property", sa.String(128), nullable=False),
        sa.Column("fields", JSONType, nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("device_id", "property", name="pk_property_overrides"),
    )


def downgrade() -> None:
    op.drop_table("property_overrides")
