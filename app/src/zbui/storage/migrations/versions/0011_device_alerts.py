# SPDX-License-Identifier: Apache-2.0
"""A device's own alert settings (docs/specs/alerts-per-device.md).

`device_alerts` holds, per device, whether its alerts are off and its overrides of rules and
built-in alerts. The downgrade drops it, so every device uses the site's settings again.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

from zbui.storage.tables import JSONType

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_alerts",
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column("off", sa.Boolean(), nullable=False),
        sa.Column("overrides", JSONType, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("device_alerts")
