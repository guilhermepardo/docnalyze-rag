"""The tests use a real Postgres, in a `_test` database (`docker compose up -d postgres`), and docnalyze-api's real
`redis-queue`, in a database of their own. docnalyze-api, Cloudinary and Cloudflare are faked: no test leaves this
machine."""

from collections.abc import Iterator

import psycopg
import pytest
from psycopg import Connection, sql
from redis import Redis

from app.config import Settings
from app.store import apply_schema

# Emptied by every test that uses it.
TEST_REDIS_DATABASE = 15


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
        redis_url=real.redis_url.rsplit("/", 1)[0] + f"/{TEST_REDIS_DATABASE}",
        api_url="http://api.test/api",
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


@pytest.fixture
def redis(settings: Settings) -> Iterator[Redis]:
    with Redis.from_url(settings.redis_url) as redis:
        redis.flushdb()
        yield redis
        redis.flushdb()


def connect(settings: Settings, name: str) -> Connection:
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=name,
        user="docnalyze_rag",
        password=settings.db_password.get_secret_value(),
    )
