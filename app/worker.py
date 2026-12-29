"""Runs the queue's jobs, one at a time: `python -m app.worker`.

Only one worker may run. Docling already uses every core and about 2 GB of memory for one PDF.
"""

import logging

from redis import Redis
from rq import Worker

from app.config import Settings
from app.jobs import INGESTIONS, REPORTS, process_killed


def create_worker(redis: Redis, worker_class: type[Worker] = Worker) -> Worker:
    return worker_class(
        # Reports first: they take no time, and an ingestion takes minutes.
        [REPORTS, INGESTIONS],
        connection=redis,
        # How often to look for jobs that died with their worker.
        maintenance_interval=60,
        work_horse_killed_handler=process_killed,
    )


def main() -> None:
    # Only warnings from libraries: httpx logs every address it calls, and Cloudinary's links are signed.
    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("rag").setLevel(logging.INFO)
    # The scheduler queues the jobs that are waiting for their next attempt.
    create_worker(Redis.from_url(Settings().redis_url)).work(with_scheduler=True)


if __name__ == "__main__":
    main()
