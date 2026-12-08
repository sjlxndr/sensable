# SPDX-License-Identifier: Apache-2.0
"""An alert's acknowledgement (docs/specs/alerts-ack.md).

`alert_state` gains who acknowledged a firing alert (`acked_by`), when (`acked_at`) and until
when (`acked_until`, null for "until it clears"). Rows written before this revision have none,
and read as not acknowledged. The downgrade drops the columns, ending every acknowledgement.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import UTCDateTime

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("alert_state") as batch:
        batch.add_column(sa.Column("acked_by", sa.String(320), nullable=True))
        batch.add_column(sa.Column("acked_at", UTCDateTime(), nullable=True))
        batch.add_column(sa.Column("acked_until", UTCDateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("alert_state") as batch:
        batch.drop_column("acked_until")
        batch.drop_column("acked_at")
        batch.drop_column("acked_by")
