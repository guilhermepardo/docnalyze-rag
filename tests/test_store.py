from uuid import uuid4

import numpy as np
import pytest
from psycopg import Connection

from app.chunk import Chunk
from app.deadline import Deadline
from app.errors import Outdated, Unavailable
from app.store import apply_schema, delete_chunks, replace_chunks


def save(connection: Connection, file_id, version: int, *texts: str, seconds: float = 30) -> None:
    chunks = [Chunk(text, "Lease > Rent", 1, 1) for text in texts]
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


def test_a_table_from_before_headings_is_upgraded_and_keeps_its_chunks(connection: Connection) -> None:
    file = uuid4()
    save(connection, file, 1, "a")
    connection.execute("ALTER TABLE chunks DROP COLUMN words, DROP COLUMN headings")

    apply_schema(connection)

    assert connection.execute("SELECT text, headings FROM chunks").fetchall() == [("a", "")]


@pytest.mark.parametrize("query", ["Vermögen", "12.3", "rent", "договор"])
def test_exact_words_are_found_in_any_language_and_in_headings(connection: Connection, query: str) -> None:
    save(connection, uuid4(), 1, "Clause 12.3 names the Vermögen and the Договор.")
    save(connection, uuid4(), 1, "Nothing here.") if query != "rent" else None

    found = connection.execute(
        "SELECT text FROM chunks WHERE words @@ plainto_tsquery('simple', %s)", [query]
    ).fetchall()

    assert len(found) == 1
