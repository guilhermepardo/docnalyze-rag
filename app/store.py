"""Step 5: the chunks in Postgres."""

from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
import psycopg
from psycopg import Connection
from psycopg_pool import ConnectionPool

from app.chunk import Chunk
from app.config import Settings


def create_pool(settings: Settings) -> ConnectionPool:
    """A closed pool: open it with `with pool:`."""
    return ConnectionPool(
        kwargs=_address(settings),
        min_size=1,
        max_size=5,
        timeout=10,
        check=ConnectionPool.check_connection,
        open=False,
    )


def connect(settings: Settings) -> Connection:
    return psycopg.connect(**_address(settings))


def _address(settings: Settings) -> dict[str, Any]:
    return {
        "host": settings.db_host,
        "port": settings.db_port,
        "dbname": settings.db_name,
        "user": "docnalyze_rag",
        "password": settings.db_password.get_secret_value(),
        "connect_timeout": 5,
    }


def apply_schema(connection: Connection) -> None:
    connection.execute(Path(__file__).with_name("schema.sql").read_text())


def replace_chunks(
    connection: Connection,
    file_id: UUID,
    chunks: list[Chunk],
    vectors: np.ndarray,
    still_exists: Callable[[], bool],
) -> bool:
    """Replace the file's chunks in one transaction: a search finds the old ones until it commits, never a mix.

    False, and nothing changes, when the file does not exist any more. That is asked under the file's lock, so a
    deletion either came before, and is seen, or waits and deletes these chunks too.
    """
    rows = [
        (file_id, position, chunk.start_page, chunk.end_page, chunk.headings, chunk.text, str(vector.tolist()))
        for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
    ]
    with connection.transaction(), connection.cursor() as cursor:
        _lock(connection, file_id)
        if not still_exists():
            return False
        cursor.execute("DELETE FROM chunks WHERE file_id = %s", [file_id])
        cursor.executemany(
            "INSERT INTO chunks (file_id, position, start_page, end_page, headings, text, embedding)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            rows,
        )

    return True


def indexed_files(connection: Connection) -> list[UUID]:
    return [file_id for (file_id,) in connection.execute("SELECT DISTINCT file_id FROM chunks")]


def delete_chunks(connection: Connection, file_id: UUID) -> None:
    with connection.transaction():
        _lock(connection, file_id)
        connection.execute("DELETE FROM chunks WHERE file_id = %s", [file_id])


def _lock(connection: Connection, file_id: UUID) -> None:
    """One change to a file at a time, until the transaction ends."""
    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [str(file_id)])
