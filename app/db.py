"""Access to Postgres, as the restricted user `docnalyze_rag_app`."""

from collections.abc import Iterable
from uuid import UUID

from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg_pool import ConnectionPool

from app.config import Settings

APP_USER = "docnalyze_rag_app"


def create_pool(settings: Settings) -> ConnectionPool:
    """A closed pool: open it with `with pool:` or `pool.open()`."""
    return ConnectionPool(
        kwargs={
            "host": settings.db_host,
            "port": settings.db_port,
            "dbname": settings.db_name,
            "user": APP_USER,
            "password": settings.db_app_password.get_secret_value(),
            "connect_timeout": 5,
        },
        min_size=1,
        max_size=10,
        configure=_configure,
        open=False,
    )


def allow_files(connection: Connection, file_ids: Iterable[UUID]) -> None:
    """Choose the files whose chunks can be read and written until the current transaction ends.

    Row-level security hides every chunk until this is called, so a query that forgets to filter by file finds
    nothing instead of everyone's documents.
    """
    connection.execute("SELECT set_config('app.file_ids', %s, true)", [",".join(str(file_id) for file_id in file_ids)])


def _configure(connection: Connection) -> None:
    register_vector(connection)
    # The pool only accepts connections without an open transaction.
    connection.commit()
