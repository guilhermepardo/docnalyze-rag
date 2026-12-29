"""Step 5: the chunks in Postgres."""

from pathlib import Path
from uuid import UUID

import numpy as np
from psycopg import Connection
from psycopg_pool import ConnectionPool

from app.chunk import Chunk
from app.config import Settings
from app.deadline import Deadline
from app.errors import Outdated


def create_pool(settings: Settings) -> ConnectionPool:
    """A closed pool: open it with `with pool:`."""
    return ConnectionPool(
        kwargs={
            "host": settings.db_host,
            "port": settings.db_port,
            "dbname": settings.db_name,
            "user": "docnalyze_rag",
            "password": settings.db_password.get_secret_value(),
            "connect_timeout": 5,
        },
        min_size=1,
        max_size=5,
        timeout=10,
        check=ConnectionPool.check_connection,
        open=False,
    )


def apply_schema(connection: Connection) -> None:
    connection.execute(Path(__file__).with_name("schema.sql").read_text())


def replace_chunks(
    connection: Connection,
    file_id: UUID,
    version: int,
    chunks: list[Chunk],
    vectors: np.ndarray,
    deadline: Deadline,
) -> None:
    """Replace the file's chunks in one transaction: a search finds the old ones until it commits, never a mix."""
    rows = [
        (
            file_id,
            position,
            version,
            chunk.start_page,
            chunk.end_page,
            chunk.headings,
            chunk.text,
            str(vector.tolist()),
        )
        for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
    ]
    with connection.transaction(), connection.cursor() as cursor:
        _lock(connection, file_id)
        newest = cursor.execute("SELECT max(version) FROM chunks WHERE file_id = %s", [file_id]).fetchone()[0]
        if newest is not None and newest > version:
            raise Outdated("A newer version of the file is already indexed.")
        cursor.execute("DELETE FROM chunks WHERE file_id = %s", [file_id])
        cursor.executemany(
            "INSERT INTO chunks (file_id, position, version, start_page, end_page, headings, text, embedding)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            rows,
        )
        # Too late means docnalyze-api may have given up on this attempt, and even deleted the file since.
        deadline.remaining()


def delete_chunks(connection: Connection, file_id: UUID) -> None:
    with connection.transaction():
        _lock(connection, file_id)
        connection.execute("DELETE FROM chunks WHERE file_id = %s", [file_id])


def _lock(connection: Connection, file_id: UUID) -> None:
    """One change to a file at a time, until the transaction ends."""
    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [str(file_id)])
