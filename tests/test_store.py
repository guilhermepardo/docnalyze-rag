import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import numpy as np
import pytest
from psycopg import Connection

from app.chunk import Chunk
from app.config import Settings
from app.store import apply_schema, delete_chunks, indexed_files, replace_chunks
from tests.conftest import connect


def save(connection: Connection, file_id, *texts: str, exists: bool = True) -> bool:
    chunks = [Chunk(text, "Lease > Rent", 1, 1) for text in texts]
    return replace_chunks(connection, file_id, chunks, np.full((len(texts), 1024), 0.5), lambda: exists)


def texts(connection: Connection, file_id) -> list[str]:
    rows = connection.execute("SELECT text FROM chunks WHERE file_id = %s ORDER BY position", [file_id])
    return [text for (text,) in rows]


def test_indexing_a_file_again_replaces_only_its_own_chunks(connection: Connection) -> None:
    file, other = uuid4(), uuid4()
    save(connection, file, "a", "b", "c")
    save(connection, other, "other")

    assert save(connection, file, "d")

    assert texts(connection, file) == ["d"]
    assert texts(connection, other) == ["other"]
    assert sorted(indexed_files(connection)) == sorted([file, other])


def test_nothing_is_saved_for_a_deleted_file(connection: Connection) -> None:
    file = uuid4()

    assert not save(connection, file, "a", exists=False)

    assert indexed_files(connection) == []


def test_a_deletion_during_the_save_waits_and_deletes_the_new_chunks(
    connection: Connection, settings: Settings
) -> None:
    file = uuid4()
    chunks = [Chunk("a", "", 1, 1)]
    with ThreadPoolExecutor() as executor, connect(settings, settings.db_name) as other:
        deletions = []

        def still_exists() -> bool:
            deletions.append(executor.submit(delete_chunks, other, file))
            time.sleep(0.2)
            assert not deletions[0].done()
            return True

        replace_chunks(connection, file, chunks, np.full((1, 1024), 0.5), still_exists)
        deletions[0].result(timeout=5)

    assert texts(connection, file) == []


def test_deleting_a_file_leaves_the_others(connection: Connection) -> None:
    file, other = uuid4(), uuid4()
    save(connection, file, "a")
    save(connection, other, "b")

    delete_chunks(connection, file)

    assert texts(connection, file) == []
    assert texts(connection, other) == ["b"]


def test_the_schema_can_be_applied_again(connection: Connection) -> None:
    file = uuid4()
    save(connection, file, "a")

    apply_schema(connection)

    assert texts(connection, file) == ["a"]


def test_an_older_table_is_upgraded_and_keeps_its_chunks(connection: Connection) -> None:
    file = uuid4()
    save(connection, file, "a")
    connection.execute(
        "ALTER TABLE chunks DROP COLUMN words, DROP COLUMN headings, ADD version bigint NOT NULL DEFAULT 1"
    )

    apply_schema(connection)

    assert connection.execute("SELECT text, headings FROM chunks").fetchall() == [("a", "")]
    assert save(connection, uuid4(), "b")


@pytest.mark.parametrize("query", ["Vermögen", "12.3", "rent", "договор"])
def test_exact_words_are_found_in_any_language_and_in_headings(connection: Connection, query: str) -> None:
    save(connection, uuid4(), "Clause 12.3 names the Vermögen and the Договор.")
    save(connection, uuid4(), "Nothing here.") if query != "rent" else None

    found = connection.execute(
        "SELECT text FROM chunks WHERE words @@ plainto_tsquery('simple', %s)", [query]
    ).fetchall()

    assert len(found) == 1
