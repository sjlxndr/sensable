# SPDX-License-Identifier: Apache-2.0
"""TimescaleDB features, applied only when the extension is available (ADR-0004).

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _timescale_available() -> bool:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    row = bind.execute(
        sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
    ).first()
    return row is not None


def upgrade() -> None:
    if not _timescale_available():
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
    op.execute(
        "SELECT create_hypertable('readings', by_range('ts', INTERVAL '7 days'),"
        " migrate_data => true, if_not_exists => true)"
    )
    op.execute(
        "ALTER TABLE readings SET (timescaledb.compress,"
        " timescaledb.compress_segmentby = 'device_id, property',"
        " timescaledb.compress_orderby = 'ts')"
    )
    op.execute(
        "SELECT add_compression_policy('readings', INTERVAL '14 days', if_not_exists => true)"
    )


def downgrade() -> None:
    if not _timescale_available():
        return
    op.execute("SELECT remove_compression_policy('readings', if_exists => true)")
