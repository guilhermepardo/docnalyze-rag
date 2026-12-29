"""The whole pipeline, run by RQ, with docnalyze-api, Cloudinary and Cloudflare faked."""

import json
import os
import signal
import time
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx2 as httpx
import pytest
from psycopg import Connection
from redis import Redis
from rq import Queue, SimpleWorker, Worker
from rq.job import Job

from app import download, embed, jobs
from app.config import Settings
from app.deadline import Deadline
from app.extract import Block, extract_blocks
from app.jobs import INGESTIONS, REPORTS, enqueue_ingestion
from app.worker import create_worker
from tests.pdfs import lease

URL = "https://api.cloudinary.com/v1_1/cloud/image/download?signature=secret"


class WithoutCommands:
    """Leaves out the thread that waits for remote commands, which nothing here sends: stopping it can take a minute."""

    def subscribe(self) -> None:
        pass


class InProcessWorker(WithoutCommands, SimpleWorker):
    """Runs the jobs in this process, so the fakes work."""


class ForkingWorker(WithoutCommands, Worker):
    """RQ's real worker, which runs each job in a process of its own."""


class Services:
    """docnalyze-api, Cloudinary and Workers AI."""

    def __init__(self) -> None:
        self.links = [httpx.Response(200, json={"url": URL})]  # The last one repeats.
        self.report_reply = httpx.Response(204)
        self.reports: list[dict] = []
        self.file = httpx.Response(200, content=b"%PDF-1.7 faked")
        self.workers_ai: httpx.Response | None = None  # None: one vector per text.
        self.batches: list[list[str]] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "api.test":
            assert request.headers["Authorization"] == "Bearer " + "t" * 32
            if request.method == "GET":
                return self.links.pop(0) if len(self.links) > 1 else self.links[0]
            if self.report_reply.is_success:
                self.reports.append({"file": request.url.path.split("/")[4], **json.loads(request.content)})
            return self.report_reply
        if request.url.host == "api.cloudinary.com":
            return self.file
        if self.workers_ai:
            return self.workers_ai
        texts = json.loads(request.content)["text"]
        self.batches.append(texts)
        return httpx.Response(200, json={"result": {"data": [[0.5] * 1024 for _ in texts]}, "success": True})

    def hosts(self) -> list[str]:
        return [request.url.host for request in self.requests]


@pytest.fixture
def services(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Services:
    services = Services()
    client = httpx.Client
    monkeypatch.setattr(jobs.httpx, "Client", lambda: client(transport=httpx.MockTransport(services)))
    monkeypatch.setattr(jobs, "Settings", lambda: settings)

    return services


@pytest.fixture
def blocks(monkeypatch: pytest.MonkeyPatch) -> list[Block]:
    """What Docling reads, faked because it takes seconds: only the tests that say so run it."""
    blocks = [Block("text", "Some text.", 1, 1)]
    monkeypatch.setattr(jobs, "extract_blocks", lambda path, deadline: blocks)

    return blocks


@pytest.fixture
def no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "INGEST_WAITS", [0])
    monkeypatch.setattr(jobs, "REPORT_WAITS", [0])


Ingest = Callable[..., UUID]


@pytest.fixture
def ingest(redis: Redis, services: Services, connection: Connection, blocks: list[Block]) -> Ingest:
    """Queue a file and run every job until none is left to run now."""

    def ingest(file: UUID | None = None) -> UUID:
        file = file or uuid4()
        assert enqueue_ingestion(redis, file)
        run(redis)
        return file

    return ingest


def run(redis: Redis) -> None:
    create_worker(redis, InProcessWorker).work(burst=True)


def count(connection: Connection) -> int:
    return connection.execute("SELECT count(*) FROM chunks").fetchone()[0]


def seconds_until_retry(redis: Redis, queue: str, job_id: str) -> float:
    at = Queue(queue, connection=redis).scheduled_job_registry.get_scheduled_time(job_id)
    return (at - datetime.now(UTC)).total_seconds()


def test_a_file_becomes_chunks_with_vectors_and_is_reported(
    ingest: Ingest, services: Services, connection: Connection, blocks: list[Block], redis: Redis
) -> None:
    blocks[:] = [Block("heading", "Rent", 1, 1, 1), Block("text", "Paid monthly.", 1, 2)]

    file = ingest()

    rows = connection.execute(
        "SELECT file_id, position, start_page, end_page, headings, text, vector_dims(embedding) FROM chunks"
    ).fetchall()
    assert rows == [(file, 0, 1, 2, "Rent", "Paid monthly.", 1024)]
    assert services.batches == [["Rent\n\nPaid monthly."]]
    assert services.reports == [{"file": str(file), "status": "indexed", "error": None}]
    workers_ai = next(request for request in services.requests if request.url.host == "api.cloudflare.com")
    assert workers_ai.headers["Authorization"] == "Bearer key"
    assert workers_ai.url.path == "/client/v4/accounts/account/ai/run/@cf/baai/bge-m3"
    assert enqueue_ingestion(redis, file)  # Nothing is left behind that would stop another ingestion.


def test_the_whole_pipeline_with_docling(
    ingest: Ingest, services: Services, connection: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "extract_blocks", extract_blocks)
    services.file = httpx.Response(200, content=lease())

    ingest()

    assert services.reports[0]["status"] == "indexed"
    headings = connection.execute("SELECT headings FROM chunks WHERE text LIKE '%| Month |%'").fetchall()
    assert headings == [("2 Payments",)]


def test_long_documents_are_embedded_in_batches(
    ingest: Ingest, services: Services, connection: Connection, blocks: list[Block]
) -> None:
    blocks[:] = [Block("text", "x" * 1000, 1, 1)] * 250

    ingest()

    assert count(connection) == 250
    assert max(map(len, services.batches)) <= embed.BATCH_SIZE


def test_a_batch_is_limited_in_characters_and_vectors_keep_their_order(settings: Settings) -> None:
    sizes = []

    def workers_ai(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["text"]
        sizes.append(sum(map(len, texts)))
        return httpx.Response(200, json={"result": {"data": [[float(text)] * 1024 for text in texts]}})

    texts = [str(number).zfill(1600) for number in range(200)]
    with httpx.Client(transport=httpx.MockTransport(workers_ai)) as client:
        vectors = embed.embed(client, settings, texts, Deadline(30))

    assert max(sizes) <= embed.BATCH_CHARS
    assert vectors[:, 0].tolist() == list(range(200))


def test_a_pdf_without_text_has_nothing_to_index_and_drops_older_chunks(
    ingest: Ingest, services: Services, connection: Connection, blocks: list[Block]
) -> None:
    file = ingest()
    blocks.clear()

    ingest(file)

    assert services.reports[-1] == {"file": str(file), "status": "no_text", "error": None}
    assert count(connection) == 0
    assert len(services.batches) == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://api.cloudinary.com/file",
        "https://127.0.0.1/file",
        "https://api.cloudinary.com.evil.test/file",
        "https://api.cloudinary.com@evil.test/file",
        "https://api.cloudinary.com:8080/file",
        "file:///etc/passwd",
    ],
)
def test_only_cloudinary_links_are_downloaded(ingest: Ingest, services: Services, url: str) -> None:
    services.links = [httpx.Response(200, json={"url": url})]

    ingest()

    assert services.reports[0]["status"] == "failed"
    assert set(services.hosts()) == {"api.test"}


def test_redirects_are_not_followed(ingest: Ingest, services: Services) -> None:
    services.file = httpx.Response(302, headers={"Location": "http://127.0.0.1/"})

    ingest()

    assert services.hosts() == ["api.test", "api.cloudinary.com"]
    assert services.reports == []


def test_files_over_the_limit_are_rejected_without_another_try(
    ingest: Ingest, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(download, "MAX_BYTES", 10)

    file = ingest()

    assert services.reports == [{"file": str(file), "status": "failed", "error": "The file is too large."}]


def test_a_temporary_error_is_tried_again_later_with_a_new_link(
    ingest: Ingest, services: Services, redis: Redis
) -> None:
    services.file = httpx.Response(500)

    file = ingest()

    assert services.reports == []
    assert 25 < seconds_until_retry(redis, INGESTIONS, f"ingest-{file}") <= 30
    assert not enqueue_ingestion(redis, file)

    services.file = httpx.Response(200, content=b"%PDF-1.7 faked")
    Queue(INGESTIONS, connection=redis).enqueue_job(Job.fetch(f"ingest-{file}", connection=redis))
    run(redis)

    assert services.reports[0]["status"] == "indexed"
    assert services.hosts().count("api.cloudinary.com") == 2


def test_the_waits_add_up_to_about_eleven_hours() -> None:
    waits = jobs.INGEST_WAITS + [jobs.INGEST_WAITS[-1]] * (jobs.INGEST_RETRIES - len(jobs.INGEST_WAITS))

    assert len(waits) == 9
    assert 10 * 3600 < sum(waits) < 12 * 3600


def test_a_file_that_always_fails_is_reported_once_after_ten_attempts(
    no_waits: None, ingest: Ingest, services: Services, redis: Redis
) -> None:
    services.file = httpx.Response(500)

    file = ingest()

    assert services.hosts().count("api.cloudinary.com") == 10
    assert services.reports == [{"file": str(file), "status": "failed", "error": jobs.GAVE_UP}]
    assert enqueue_ingestion(redis, file)


@pytest.mark.parametrize(
    ("reply", "reported"),
    [
        (httpx.Response(429, json={"errors": [{"code": 3040, "message": "busy"}]}), False),
        (httpx.Response(401, json={"errors": [{"code": 10000, "message": "token"}]}), False),
        (httpx.Response(500, text="oops"), False),
        (httpx.Response(200, json={"result": {"data": []}}), False),
        (httpx.Response(200, json={"result": {"data": [[0.5]]}}), False),
        (httpx.Response(200, json={"result": {"data": [[None] * 1024]}}), False),
        (httpx.Response(400, json={"errors": [{"code": 3003, "message": "bad"}]}), True),
    ],
)
def test_other_workers_ai_failures(
    ingest: Ingest, services: Services, connection: Connection, redis: Redis, reply: httpx.Response, reported: bool
) -> None:
    services.workers_ai = reply

    file = ingest()

    assert [report["status"] for report in services.reports] == (["failed"] if reported else [])
    assert Job.exists(f"ingest-{file}", connection=redis) != reported
    assert count(connection) == 0


def test_a_used_up_quota_stops_ingestions_until_it_resets(
    ingest: Ingest, services: Services, connection: Connection, redis: Redis
) -> None:
    services.workers_ai = httpx.Response(429, json={"errors": [{"code": 3036, "message": "used up"}]})
    file = ingest()

    assert 0 < redis.ttl(jobs.QUOTA_KEY) <= 24 * 3600 + 60
    services.requests.clear()
    ingest(file)  # As the next `files:sync` does. The first one used no attempt and left nothing behind.
    assert services.requests == []

    services.workers_ai = None
    redis.delete(jobs.QUOTA_KEY)
    ingest(file)
    assert services.reports == [{"file": str(file), "status": "indexed", "error": None}]


@pytest.mark.parametrize("reply", [httpx.Response(500), httpx.Response(401), httpx.Response(404), httpx.Response(200)])
def test_without_docnalyze_api_an_ingestion_ends_and_can_be_queued_again(
    ingest: Ingest, services: Services, redis: Redis, reply: httpx.Response
) -> None:
    services.links = [reply]

    file = ingest()

    assert services.hosts() == ["api.test"]
    assert enqueue_ingestion(redis, file)


def test_only_the_report_is_repeated_when_docnalyze_api_is_down(
    ingest: Ingest, services: Services, connection: Connection, redis: Redis
) -> None:
    services.report_reply = httpx.Response(500)

    file = ingest()

    assert count(connection) == 1
    assert 290 < seconds_until_retry(redis, REPORTS, f"report-{file}") <= 300
    assert not enqueue_ingestion(redis, file)

    services.report_reply = httpx.Response(204)
    Queue(REPORTS, connection=redis).enqueue_job(Job.fetch(f"report-{file}", connection=redis))
    run(redis)

    assert services.reports == [{"file": str(file), "status": "indexed", "error": None}]
    assert services.hosts().count("api.cloudinary.com") == 1


def test_a_report_that_gives_up_lets_the_file_be_ingested_again(
    no_waits: None, ingest: Ingest, services: Services, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "REPORT_RETRIES", 2)
    services.report_reply = httpx.Response(500)

    file = ingest()

    assert services.hosts().count("api.test") == 2 + 3  # Two for the link, then the reports.
    assert enqueue_ingestion(redis, file)


def test_a_deleted_file_is_dropped(ingest: Ingest, services: Services) -> None:
    services.links = [httpx.Response(410)]

    ingest()

    assert services.hosts() == ["api.test"]


def test_a_file_deleted_while_it_is_ingested_leaves_no_chunks(
    ingest: Ingest, services: Services, connection: Connection
) -> None:
    services.links.append(httpx.Response(410))

    ingest()

    assert count(connection) == 0
    assert services.reports == []


def test_work_is_saved_when_docnalyze_api_goes_down_during_it(
    ingest: Ingest, services: Services, connection: Connection
) -> None:
    services.links.append(httpx.Response(500))

    ingest()

    assert count(connection) == 1


def test_failures_are_logged_with_the_file_and_without_its_link(
    ingest: Ingest, services: Services, caplog: pytest.LogCaptureFixture
) -> None:
    services.file = httpx.Response(500)

    file = ingest()

    assert str(file) in caplog.text
    assert "signature" not in caplog.text


@pytest.mark.parametrize("attempts", [1, 2])
def test_a_killed_process_counts_as_an_attempt(
    services: Services, redis: Redis, monkeypatch: pytest.MonkeyPatch, attempts: int
) -> None:
    monkeypatch.setattr(jobs, "INGEST_WAITS", [0])
    monkeypatch.setattr(jobs, "INGEST_RETRIES", attempts)

    def die(*args) -> None:
        redis.incr("attempts")
        os.kill(os.getpid(), signal.SIGKILL)

    monkeypatch.setattr(jobs, "extract_blocks", die)
    monkeypatch.setattr(jobs.api, "report", lambda http, settings, file, *result: redis.rpush("reported", *result))
    file = uuid4()
    enqueue_ingestion(redis, file)

    create_worker(redis, ForkingWorker).work(burst=True)

    assert int(redis.get("attempts")) == attempts + 1
    assert redis.lrange("reported", 0, -1) == [b"failed", jobs.GAVE_UP.encode()]


def test_a_job_whose_worker_died_is_tried_again(
    services: Services, redis: Redis, connection: Connection, blocks: list[Block]
) -> None:
    file = uuid4()
    enqueue_ingestion(redis, file)
    queue = Queue(INGESTIONS, connection=redis)
    worker = create_worker(redis, InProcessWorker)
    job, _ = Queue.dequeue_any([queue], timeout=None, connection=redis)
    worker.prepare_job_execution(job)
    worker.prepare_execution(job)
    assert not enqueue_ingestion(redis, file)

    # As the next worker does, once the dead one's last sign of life is too old.
    queue.started_job_registry.cleanup(timestamp=time.time() + 3600)

    assert 25 < seconds_until_retry(redis, INGESTIONS, f"ingest-{file}") <= 30


def test_an_ingestion_that_takes_too_long_is_worth_another_try(
    ingest: Ingest, settings: Settings, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ingest_deadline_seconds", 0)

    file = ingest()

    assert Job.exists(f"ingest-{file}", connection=redis)
