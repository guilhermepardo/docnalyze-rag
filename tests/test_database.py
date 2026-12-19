from uuid import UUID, uuid4

import pytest
from pgvector import Vector
from psycopg import Connection, errors

from app.db import allow_files


def vector(*start: float) -> Vector:
    """A vector of 1,024 numbers that starts with these ones."""
    return Vector([*start, *[0.0] * (1024 - len(start))])


def add_document(connection: Connection, *texts: str) -> UUID:
    """A document with one chunk per text. No file is allowed afterwards."""
    file_id = uuid4()
    connection.execute("INSERT INTO documents (file_id, version, ingestion_id) VALUES (%s, 1, %s)", [file_id, uuid4()])
    allow_files(connection, [file_id])
    for position, text in enumerate(texts):
        add_chunk(connection, file_id, position, text)
    allow_files(connection, [])

    return file_id


def add_chunk(connection: Connection, file_id: UUID, position: int, text: str, embedding: Vector | None = None) -> None:
    connection.execute(
        "INSERT INTO chunks (file_id, position, start_page, end_page, text, embedding) VALUES (%s, %s, 1, 1, %s, %s)",
        [file_id, position, text, embedding or vector(1.0, float(position))],
    )


def visible_texts(connection: Connection) -> list[str]:
    """What a query that forgets to filter by file finds."""
    return [text for (text,) in connection.execute("SELECT text FROM chunks ORDER BY text")]


def test_no_chunk_is_visible_until_files_are_allowed(connection: Connection) -> None:
    add_document(connection, "a")

    assert visible_texts(connection) == []


def test_only_the_chunks_of_allowed_files_are_visible(connection: Connection) -> None:
    first, _, third = add_document(connection, "a"), add_document(connection, "b"), add_document(connection, "c")

    allow_files(connection, [first, third])

    assert visible_texts(connection) == ["a", "c"]


def test_allowed_files_are_forgotten_when_the_transaction_ends(connection: Connection) -> None:
    file_id = add_document(connection, "a")
    with connection.transaction(force_rollback=True):
        allow_files(connection, [file_id])
        assert visible_texts(connection) == ["a"]

    assert visible_texts(connection) == []


def test_chunks_of_other_files_cannot_be_written(connection: Connection) -> None:
    allowed, other = add_document(connection), add_document(connection)
    allow_files(connection, [allowed])

    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        add_chunk(connection, other, 0, "b")


def test_chunks_of_other_files_cannot_be_deleted(connection: Connection) -> None:
    allowed, other = add_document(connection, "a"), add_document(connection, "b")
    allow_files(connection, [allowed])

    assert connection.execute("DELETE FROM chunks").rowcount == 1

    allow_files(connection, [allowed, other])
    assert visible_texts(connection) == ["b"]


def test_chunks_are_ordered_by_how_close_their_vectors_are(connection: Connection) -> None:
    file_id = add_document(connection, "near", "middle", "far")
    allow_files(connection, [file_id])

    rows = connection.execute("SELECT text FROM chunks ORDER BY embedding <=> %s", [vector(1.0)])

    assert [text for (text,) in rows] == ["near", "middle", "far"]


def test_vectors_of_another_size_are_refused(connection: Connection) -> None:
    file_id = add_document(connection)
    allow_files(connection, [file_id])

    with pytest.raises(errors.DataException, match="expected 1024 dimensions"):
        add_chunk(connection, file_id, 0, "a", Vector([1.0, 2.0]))


def test_deleting_a_document_deletes_its_chunks(connection: Connection) -> None:
    file_id = add_document(connection, "a")

    connection.execute("DELETE FROM documents WHERE file_id = %s", [file_id])

    allow_files(connection, [file_id])
    assert visible_texts(connection) == []


def test_unknown_statuses_are_refused(connection: Connection) -> None:
    file_id = add_document(connection)

    with pytest.raises(errors.CheckViolation):
        connection.execute("UPDATE documents SET status = 'done' WHERE file_id = %s", [file_id])


@pytest.mark.parametrize(
    "statement",
    ["CREATE TABLE other (id int)", "DROP TABLE chunks", "ALTER TABLE chunks DISABLE ROW LEVEL SECURITY"],
)
def test_the_app_cannot_change_tables(connection: Connection, statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        connection.execute(statement)
