# SPDX-License-Identifier: Apache-2.0
"""Alembic environment. The app passes a live connection via ``config.attributes``."""

from alembic import context

from sensable.storage.tables import metadata

connection = context.config.attributes.get("connection")
if connection is None:  # offline/autogenerate from the CLI: use the URL in the config
    from sqlalchemy import create_engine

    engine = create_engine(context.config.get_main_option("sqlalchemy.url") or "")
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
else:
    # render_as_batch: SQLite can't ALTER most things; batch mode rebuilds tables instead.
    context.configure(connection=connection, target_metadata=metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
