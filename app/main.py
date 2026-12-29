"""The HTTP API, for docnalyze-api only. Run it with `uvicorn --factory app.main:create_app --port 8100`.

It only queues ingestions (app/jobs.py): app/worker.py does them, and reports to docnalyze-api.
"""

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg_pool import PoolTimeout
from pydantic import BaseModel
from redis import Redis, RedisError

from app.config import Settings
from app.jobs import enqueue_ingestion
from app.store import apply_schema, create_pool, delete_chunks, indexed_files

logger = logging.getLogger("uvicorn.error")


class IngestRequest(BaseModel):
    file_ids: list[UUID]


class IngestResponse(BaseModel):
    # Without the files that were already waiting.
    queued: int


class FilesResponse(BaseModel):
    file_ids: list[UUID]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    pool = create_pool(settings)
    redis = Redis.from_url(settings.redis_url, socket_connect_timeout=5, socket_timeout=5)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with redis, pool:
            with pool.connection() as connection:
                apply_schema(connection)
            yield

    def authenticate(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
    ):
        token = credentials.credentials if credentials else ""
        if not secrets.compare_digest(token.encode(), settings.api_token.get_secret_value().encode()):
            raise HTTPException(status_code=401, detail="Unauthenticated.")

    # No public documentation pages: only docnalyze-api calls this service.
    app = FastAPI(title="Docnalyze RAG", lifespan=lifespan, openapi_url=None)

    @app.exception_handler(PoolTimeout)
    @app.exception_handler(psycopg.OperationalError)
    def database_unavailable(request: Request, error: Exception) -> JSONResponse:
        logger.warning("Database error: %s", error)
        return JSONResponse({"message": "The database is unavailable."}, status_code=503)

    @app.exception_handler(RedisError)
    def queue_unavailable(request: Request, error: RedisError) -> JSONResponse:
        logger.warning("Redis error: %s", error)
        return JSONResponse({"message": "The queue is unavailable."}, status_code=503)

    @app.get("/health")
    def health() -> dict[str, str]:
        with pool.connection(timeout=2) as connection:
            connection.execute("SELECT 1")
        return {"status": "ok"}

    @app.post("/ingest", status_code=202, dependencies=[Depends(authenticate)])
    def ingest(request: IngestRequest) -> IngestResponse:
        """Safe to repeat: files that are already waiting are skipped."""
        return IngestResponse(queued=sum(enqueue_ingestion(redis, file_id) for file_id in request.file_ids))

    @app.get("/files", dependencies=[Depends(authenticate)])
    def files() -> FilesResponse:
        """The files that have chunks, for docnalyze-api to find the ones it deleted."""
        with pool.connection() as connection:
            return FilesResponse(file_ids=indexed_files(connection))

    @app.delete("/files/{file_id}", status_code=204, dependencies=[Depends(authenticate)])
    def delete(file_id: UUID) -> None:
        """A waiting ingestion needs nothing: it ends when docnalyze-api answers that the file is gone."""
        with pool.connection() as connection:
            delete_chunks(connection, file_id)

    return app
