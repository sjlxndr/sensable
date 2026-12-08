# SPDX-License-Identifier: Apache-2.0
"""Saved preferences hold only the user's own choices, so the site's defaults reach the rest
(docs/specs/site-settings.md, Behavior 4): remove each key that a site default exists for and
whose stored value is the built-in one, and a `display` object left empty.

The downgrade leaves rows as they are: older code fills missing keys from its built-in values,
which are the ones removed.

Revision ID: 0009
Revises: 0008
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

from sensable.storage.tables import JSONType

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

# The built-in values at this revision; a later change to `DEFAULT_PREFS` must not change this.
BUILT_IN: dict[str, dict[str, Any]] = {
    "push": {"enabled": True, "min_severity": "warning", "resolved": True, "sticky_critical": True},
    "display": {"theme": "system", "clock": None, "range_hours": 24},
}

users = sa.table("users", sa.column("id", sa.String()), sa.column("prefs", JSONType))


def stripped(prefs: dict[str, Any]) -> dict[str, Any]:
    out = dict(prefs)
    for group, values in BUILT_IN.items():
        own = out.get(group)
        if not isinstance(own, dict):
            continue
        kept = {k: v for k, v in own.items() if not (k in values and v == values[k])}
        if kept or group != "display":
            out[group] = kept
        else:
            del out[group]
    return out


def upgrade() -> None:
    conn = op.get_bind()
    for row in conn.execute(sa.select(users.c.id, users.c.prefs)).all():
        new = stripped(row.prefs or {})
        if new != row.prefs:
            conn.execute(sa.update(users).where(users.c.id == row.id).values(prefs=new))


def downgrade() -> None:
    pass
