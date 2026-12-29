"""The HTTP API, for docnalyze-api only. Run it with `uvicorn --factory app.main:create_app --port 8100`.

docnalyze-api's queue calls it and waits for the answer: retries, delays and each file's status are kept there.
"""

import logging
import secrets
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import httpx2 as httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, Field

from app.chunk import chunk_blocks
from app.config import Settings
from app.deadline import Deadline
from app.download import download
from app.embed import embed
from app.errors import Outdated, Rejected, Unavailable
from app.extract import extract_blocks, turn_to_read
from app.store import apply_schema, create_pool, delete_chunks, replace_chunks

logger = logging.getLogger("uvicorn.error")


class IngestRequest(BaseModel):
    file_id: UUID
    version: int = Field(ge=0)
    url: str


class IngestResponse(BaseModel):
    # no_text: nothing to index, such as a scanned PDF.
    status: Literal["indexed", "no_text"]
    chunks: int


def create_app(settings: Settings | None = None, http: httpx.Client | None = None) -> FastAPI:
    settings = settings or Settings()
    http = http or httpx.Client()
    pool = create_pool(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with http, pool:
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

    @app.exception_handler(Rejected)
    def rejected(request: Request, error: Rejected) -> JSONResponse:
        return JSONResponse({"message": str(error)}, status_code=422)

    @app.exception_handler(Outdated)
    def outdated(request: Request, error: Outdated) -> JSONResponse:
        return JSONResponse({"message": str(error)}, status_code=409)

    @app.exception_handler(Unavailable)
    def unavailable(request: Request, error: Unavailable) -> JSONResponse:
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
        return JSONResponse({"message": str(error)}, status_code=503, headers=headers)

    @app.exception_handler(PoolTimeout)
    @app.exception_handler(psycopg.OperationalError)
    def database_unavailable(request: Request, error: Exception) -> JSONResponse:
        logger.warning("Database error: %s", error)
        return JSONResponse({"message": "The database is unavailable."}, status_code=503)

    @app.get("/health")
    def health() -> dict[str, str]:
        with pool.connection(timeout=2) as connection:
            connection.execute("SELECT 1")
        return {"status": "ok"}

    @app.post("/ingest", dependencies=[Depends(authenticate)])
    def ingest(request: IngestRequest) -> IngestResponse:
        try:
            return _ingest(request)
        except (Rejected, Unavailable) as error:
            logger.warning("Could not ingest %s: %s", request.file_id, error)
            raise

    def _ingest(request: IngestRequest) -> IngestResponse:
        deadline = Deadline(settings.ingest_deadline_seconds)
        with turn_to_read(), tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "file.pdf"
            download(http, request.url, path, deadline)
            blocks = extract_blocks(path, deadline)

        chunks = chunk_blocks(blocks)
        vectors = embed(http, settings, [chunk.text_with_headings for chunk in chunks], deadline)
        with pool.connection() as connection:
            replace_chunks(connection, request.file_id, request.version, chunks, vectors, deadline)
        logger.info("Ingested %s: %d blocks, %d chunks", request.file_id, len(blocks), len(chunks))

        return IngestResponse(status="indexed" if chunks else "no_text", chunks=len(chunks))

    @app.delete("/files/{file_id}", status_code=204, dependencies=[Depends(authenticate)])
    def delete(file_id: UUID) -> None:
        with pool.connection() as connection:
            delete_chunks(connection, file_id)

    return app
