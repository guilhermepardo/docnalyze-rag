"""The HTTP API, for docnalyze-api only. Run it with `uvicorn --factory app.api.main:create_app --port 8100`."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException
from psycopg_pool import PoolTimeout

from app.config import Settings
from app.db import create_pool

HEALTH_TIMEOUT_SECONDS = 2

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    pool = create_pool(settings or Settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Does not wait for the database: the API starts without it and connects once it is up.
        pool.open()
        try:
            yield
        finally:
            pool.close()

    # No public documentation pages: only docnalyze-api calls this service.
    app = FastAPI(title="Docnalyze RAG", lifespan=lifespan, openapi_url=None)

    @app.get("/health")
    def health() -> dict[str, str]:
        """Whether the API and its database work. The only route that needs no signature."""
        try:
            with pool.connection(timeout=HEALTH_TIMEOUT_SECONDS) as connection:
                connection.execute("SELECT 1")
        except (PoolTimeout, psycopg.Error) as error:
            logger.warning("Health check failed: %s", error)
            raise HTTPException(status_code=503, detail="The database is unavailable.") from error

        return {"status": "ok"}

    return app
