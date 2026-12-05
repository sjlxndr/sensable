# SPDX-License-Identifier: Apache-2.0
"""Alert rules in the database, and an alert's level (docs/specs/alerts-switch.md).

`alert_rules` holds the rules once the `alerts` area is switched. `alert_state` gains the
alert's current level (`severity`) and the highest it reached while firing (`peak`); both are
null on rows written before this revision, which read as the rule's one level or the built-in's
severity. The downgrade drops the table and the columns, losing the database's rules, and
removes `alerts.source` and `alerts.settings` from `kv`, so the file sets alerts again.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alert_rules",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "spec",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
    )
    with op.batch_alter_table("alert_state") as batch:
        batch.add_column(sa.Column("severity", sa.String(16), nullable=True))
        batch.add_column(sa.Column("peak", sa.String(16), nullable=True))


def downgrade() -> None:
    # Without its rules the area cannot stay switched: the file sets alerts again.
    op.execute(sa.text("DELETE FROM kv WHERE key IN ('alerts.settings', 'alerts.source')"))
    with op.batch_alter_table("alert_state") as batch:
        batch.drop_column("peak")
        batch.drop_column("severity")
    op.drop_table("alert_rules")
