# SPDX-License-Identifier: Apache-2.0
"""Device labels set in Sensable (docs/specs/device-labels.md).

`device_settings.label` is null for the Zigbee2MQTT friendly name, or the label shown. The
downgrade drops it and forgets that the file's labels were copied, so the first start after an
upgrade copies them again.

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("device_settings") as batch:
        batch.add_column(sa.Column("label", sa.String(60), nullable=True))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM kv WHERE key = 'device_settings.labels'"))
    with op.batch_alter_table("device_settings") as batch:
        batch.drop_column("label")
