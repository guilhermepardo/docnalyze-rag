"""The queue, kept by RQ in docnalyze-api's `redis-queue`, and its two jobs: ingest a file, and report how it went."""

import logging
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx2 as httpx
from redis import Redis
from rq import Callback, Queue, Retry, get_current_job
from rq.exceptions import DuplicateJobError, NoSuchJobError
from rq.job import Job, JobStatus

from app import api
from app.chunk import chunk_blocks
from app.config import Settings
from app.deadline import Deadline
from app.download import download
from app.embed import embed
from app.errors import Postponed, QuotaUsedUp, Rejected
from app.extract import extract_blocks
from app.store import connect, replace_chunks

logger = logging.getLogger("rag")

INGESTIONS = "ingestions"
REPORTS = "reports"

# Seconds to wait before each new attempt; the last one repeats. Ten attempts, in about eleven hours.
INGEST_RETRIES = 9
INGEST_WAITS = [30, 120, 600, 1800, 7200]
# Every five minutes for a day. After that, docnalyze-api's `files:sync` has the file ingested again.
REPORT_RETRIES = 288
REPORT_WAITS = [300]

# Longer than an ingestion's own deadline (INGEST_DEADLINE_SECONDS), which ends it more cleanly.
INGEST_TIMEOUT_SECONDS = 600
REPORT_TIMEOUT_SECONDS = 60

# In Redis while Workers AI's daily quota is used up.
QUOTA_KEY = "docnalyze-rag:quota-used-up"

GAVE_UP = "The file could not be indexed after several attempts."


def enqueue_ingestion(redis: Redis, file_id: UUID) -> bool:
    """False when the file already has an ingestion or a report on its way."""
    if _is_waiting(redis, _report_id(file_id)) or _is_waiting(redis, _ingestion_id(file_id)):
        return False
    try:
        Queue(INGESTIONS, connection=redis).enqueue(
            ingest,
            file_id,
            job_id=_ingestion_id(file_id),
            unique=True,
            job_timeout=INGEST_TIMEOUT_SECONDS,
            retry=Retry(max=INGEST_RETRIES, interval=INGEST_WAITS),
            result_ttl=0,
            on_failure=Callback(ingestion_failed),
        )
    except DuplicateJobError:  # Another request was faster.
        return False

    return True


def enqueue_report(redis: Redis, file_id: UUID, status: api.Status, error: str | None = None) -> None:
    Queue(REPORTS, connection=redis).enqueue(
        report,
        file_id,
        status,
        error,
        job_id=_report_id(file_id),
        job_timeout=REPORT_TIMEOUT_SECONDS,
        retry=Retry(max=REPORT_RETRIES, interval=REPORT_WAITS),
        result_ttl=0,
    )


def ingest(file_id: UUID) -> None:
    """Any other error than these is raised, for RQ to try again."""
    redis = get_current_job().connection
    if redis.exists(QUOTA_KEY):
        return

    try:
        chunks = _ingest(file_id)
    except Rejected as error:
        logger.warning("Could not ingest %s: %s", file_id, error)
        enqueue_report(redis, file_id, "failed", str(error))
    except Postponed as error:
        logger.warning("Postponed %s: %s", file_id, error)
        if isinstance(error, QuotaUsedUp):
            redis.set(QUOTA_KEY, 1, ex=error.seconds)
    else:
        if chunks is None:
            logger.info("Skipped %s: it was deleted", file_id)
            return
        logger.info("Ingested %s: %d chunks", file_id, chunks)
        enqueue_report(redis, file_id, "indexed" if chunks else "no_text")


def report(file_id: UUID, status: api.Status, error: str | None) -> None:
    with httpx.Client() as http:
        api.report(http, Settings(), file_id, status, error)


def ingestion_failed(job: Job, redis: Redis, *error: Any) -> None:
    """Called by RQ after every attempt that raised an error or died with its worker. Reports only the last one."""
    logger.warning("An attempt to ingest %s failed, %d left", job.args[0], job.retries_left or 0)
    if not job.retries_left:
        enqueue_report(redis, job.args[0], "failed", GAVE_UP)


def process_killed(job: Job, *status: Any) -> None:
    """Called by RQ when a job's process died, for example for lack of memory: RQ does not call `on_failure` then."""
    if job.origin == INGESTIONS:
        ingestion_failed(job, job.connection)


def _ingest(file_id: UUID) -> int | None:
    """The number of chunks, or None when the file was deleted."""
    settings = Settings()
    deadline = Deadline(settings.ingest_deadline_seconds)
    with httpx.Client() as http:
        url = api.download_url(http, settings, file_id)
        if url is None:
            return None

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "file.pdf"
            download(http, url, path, deadline)
            blocks = extract_blocks(path, deadline)

        chunks = chunk_blocks(blocks)
        vectors = embed(http, settings, [chunk.text_with_headings for chunk in chunks], deadline)

        def still_exists() -> bool:
            try:
                return api.download_url(http, settings, file_id) is not None
            except Postponed:  # Minutes of work are not thrown away for this: `files:sync` deletes leftovers.
                return True

        with connect(settings) as connection:
            saved = replace_chunks(connection, file_id, chunks, vectors, still_exists)

    return len(chunks) if saved else None


def _is_waiting(redis: Redis, job_id: str) -> bool:
    """Queued, running or between attempts. RQ keeps failed jobs for a year: those are deleted, to make room."""
    try:
        job = Job.fetch(job_id, connection=redis)
    except NoSuchJobError:
        return False
    if job.get_status(refresh=False) not in (JobStatus.FAILED, JobStatus.STOPPED, JobStatus.CANCELED):
        return True
    job.delete()

    return False


def _ingestion_id(file_id: UUID) -> str:
    return f"ingest-{file_id}"


def _report_id(file_id: UUID) -> str:
    return f"report-{file_id}"
