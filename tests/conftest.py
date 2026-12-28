"""The tests use a real Postgres, in a `_test` database (`docker compose up -d postgres`). Cloudinary and Cloudflare are
faked: no test leaves this machine."""

from collections.abc import Iterator

import psycopg
import pytest
from psycopg import Connection, sql

from app.config import Settings
from app.store import apply_schema


@pytest.fixture(scope="session")
def settings() -> Settings:
    real = Settings()
    name = f"{real.db_name}_test"
    with connect(real, real.db_name) as connection:
        connection.autocommit = True
        connection.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))

    return Settings(
        _env_file=None,
        db_host=real.db_host,
        db_port=real.db_port,
        db_name=name,
        db_password=real.db_password,
        api_token="t" * 32,
        cloudflare_account_id="account",
        cloudflare_workers_ai_api_key="key",
    )


@pytest.fixture
def connection(settings: Settings) -> Iterator[Connection]:
    with connect(settings, settings.db_name) as connection:
        connection.autocommit = True
        apply_schema(connection)
        connection.execute("TRUNCATE chunks")
        yield connection


def connect(settings: Settings, name: str) -> Connection:
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=name,
        user="docnalyze_rag",
        password=settings.db_password.get_secret_value(),
    )
