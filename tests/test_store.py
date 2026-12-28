from uuid import uuid4

import numpy as np
import pytest
from psycopg import Connection

from app.chunk import Chunk
from app.deadline import Deadline
from app.errors import Outdated, Unavailable
from app.store import apply_schema, delete_chunks, replace_chunks


def save(connection: Connection, file_id, version: int, *texts: str, seconds: float = 30) -> None:
    chunks = [Chunk(text, 1, 1) for text in texts]
    replace_chunks(connection, file_id, version, chunks, np.full((len(texts), 1024), 0.5), Deadline(seconds))


def texts(connection: Connection, file_id) -> list[str]:
    rows = connection.execute("SELECT text FROM chunks WHERE file_id = %s ORDER BY position", [file_id])
    return [text for (text,) in rows]


def test_a_new_version_replaces_only_its_own_file(connection: Connection) -> None:
    file, other = uuid4(), uuid4()
    save(connection, file, 1, "a", "b", "c")
    save(connection, other, 1, "other")

    save(connection, file, 2, "d")

    assert texts(connection, file) == ["d"]
    assert texts(connection, other) == ["other"]


def test_the_same_version_can_be_indexed_again(connection: Connection) -> None:
    file = uuid4()
    save(connection, file, 1, "a")
    save(connection, file, 1, "b")

    assert texts(connection, file) == ["b"]


def test_an_older_version_never_replaces_a_newer_one(connection: Connection) -> None:
    file = uuid4()
    save(connection, file, 2, "new")

    with pytest.raises(Outdated):
        save(connection, file, 1, "old")

    assert texts(connection, file) == ["new"]


def test_nothing_is_saved_after_the_deadline(connection: Connection) -> None:
    file = uuid4()
    save(connection, file, 1, "a")

    with pytest.raises(Unavailable):
        save(connection, file, 2, "late", seconds=0)

    assert texts(connection, file) == ["a"]


def test_deleting_a_file_leaves_the_others(connection: Connection) -> None:
    file, other = uuid4(), uuid4()
    save(connection, file, 1, "a")
    save(connection, other, 1, "b")

    delete_chunks(connection, file)

    assert texts(connection, file) == []
    assert texts(connection, other) == ["b"]


def test_the_schema_can_be_applied_again(connection: Connection) -> None:
    file = uuid4()
    save(connection, file, 1, "a")

    apply_schema(connection)

    assert texts(connection, file) == ["a"]
