"""The tests use a real Postgres, in the `_testing` database (`docker compose up -d`)."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from psycopg import Connection

from app.config import Settings
from app.db import create_pool


@pytest.fixture(scope="session")
def settings() -> Settings:
    settings = Settings()

    return settings.model_copy(update={"db_name": f"{settings.db_name}_testing"})


@pytest.fixture(scope="session")
def migrated_database(settings: Settings) -> None:
    """Undo every migration and run them again, so both directions are tested."""
    config = Config(Path(__file__).parent.parent / "alembic.ini")
    config.attributes["db_name"] = settings.db_name
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


@pytest.fixture
def connection(settings: Settings, migrated_database: None) -> Iterator[Connection]:
    """A connection as the app's user. What a test writes is undone, as long as it does not commit."""
    with create_pool(settings) as pool, pool.connection() as connection:
        yield connection
        connection.rollback()
