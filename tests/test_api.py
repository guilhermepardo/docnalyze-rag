"""The HTTP API: it queues, lists and deletes. What the jobs do is in test_jobs.py."""

from collections.abc import Iterator
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from psycopg import Connection
from redis import Redis
from rq.job import Job, JobStatus

from app.chunk import Chunk
from app.config import Settings
from app.jobs import INGESTIONS, enqueue_report
from app.main import create_app
from app.store import replace_chunks


@pytest.fixture
def api(settings: Settings, connection: Connection, redis: Redis) -> Iterator[TestClient]:
    with TestClient(create_app(settings), headers={"Authorization": "Bearer " + "t" * 32}) as client:
        yield client


def test_files_are_queued_once(api: TestClient, redis: Redis) -> None:
    files = [str(uuid4()), str(uuid4())]

    first = api.post("/ingest", json={"file_ids": files[:1]})
    second = api.post("/ingest", json={"file_ids": files})

    assert (first.status_code, first.json()) == (202, {"queued": 1})
    assert (second.status_code, second.json()) == (202, {"queued": 1})
    assert redis.lrange(f"rq:queue:{INGESTIONS}", 0, -1) == [f"ingest-{file}".encode() for file in files]


def test_a_file_whose_report_is_waiting_is_not_ingested_again(api: TestClient, redis: Redis) -> None:
    file = uuid4()
    enqueue_report(redis, file, "indexed")

    assert api.post("/ingest", json={"file_ids": [str(file)]}).json() == {"queued": 0}


def test_a_file_that_gave_up_can_be_queued_again(api: TestClient, redis: Redis) -> None:
    file = str(uuid4())
    api.post("/ingest", json={"file_ids": [file]})
    job = Job.fetch(f"ingest-{file}", connection=redis)
    redis.delete(f"rq:queue:{INGESTIONS}")
    job.set_status(JobStatus.FAILED)

    assert api.post("/ingest", json={"file_ids": [file]}).json() == {"queued": 1}
    assert redis.llen(f"rq:queue:{INGESTIONS}") == 1


def test_without_redis_the_queue_is_unavailable_and_the_rest_works(settings: Settings, connection: Connection) -> None:
    app = create_app(settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"}))
    with TestClient(app, headers={"Authorization": "Bearer " + "t" * 32}) as api:
        response = api.post("/ingest", json={"file_ids": [str(uuid4())]})

        assert (response.status_code, response.json()) == (503, {"message": "The queue is unavailable."})
        assert api.get("/files").json() == {"file_ids": []}


def test_files_with_chunks_are_listed_and_deleted(api: TestClient, connection: Connection) -> None:
    file = uuid4()
    replace_chunks(connection, file, [Chunk("a", "", 1, 1)] * 2, np.full((2, 1024), 0.5), lambda: True)

    assert api.get("/files").json() == {"file_ids": [str(file)]}
    assert api.delete(f"/files/{file}").status_code == 204
    assert api.delete(f"/files/{file}").status_code == 204
    assert api.get("/files").json() == {"file_ids": []}


@pytest.mark.parametrize("authorization", ["", "Bearer wrong", "Bearer é", "Basic " + "t" * 32])
def test_the_token_is_required(api: TestClient, authorization: str) -> None:
    headers = {"Authorization": authorization.encode()}

    assert api.post("/ingest", headers=headers, json={}).status_code == 401
    assert api.get("/files", headers=headers).status_code == 401
    assert api.delete(f"/files/{uuid4()}", headers=headers).status_code == 401


def test_health_needs_no_token_and_docs_are_not_published(api: TestClient) -> None:
    api.headers.pop("Authorization")

    assert api.get("/health").json() == {"status": "ok"}
    assert [api.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")] == [404, 404, 404]
