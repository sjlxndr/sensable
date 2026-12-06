# SPDX-License-Identifier: Apache-2.0
"""The readings a device's card shows (docs/specs/card-properties.md).

`device_settings.card_properties` is null for the automatic choice, or the property names in the
card's order. The downgrade drops it, so every card is automatic again.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("device_settings") as batch:
        batch.add_column(sa.Column("card_properties", JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("device_settings") as batch:
        batch.drop_column("card_properties")
