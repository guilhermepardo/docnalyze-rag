"""Runs the migrations as the tables' owner. Migrations are plain SQL: there are no models to compare with."""

from alembic import context
from sqlalchemy import URL, create_engine, pool

from app.config import MigrationSettings

settings = MigrationSettings()
url = URL.create(
    "postgresql+psycopg",
    username="docnalyze_rag_owner",
    password=settings.db_owner_password.get_secret_value(),
    host=settings.db_host,
    port=settings.db_port,
    # The tests migrate their own database.
    database=context.config.attributes.get("db_name", settings.db_name),
)

with create_engine(url, poolclass=pool.NullPool).connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
