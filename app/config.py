"""Settings, read from the environment and .env. A missing one stops the program when it starts."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    db_host: str
    db_port: int = 5432
    db_name: str
    db_password: SecretStr = Field(min_length=1)

    # docnalyze-api's `redis-queue`. Laravel uses database 0.
    redis_url: str = "redis://127.0.0.1:6380/1"
    api_url: str = "http://127.0.0.1:8000/api"
    # Shared by both services, and used in both directions.
    api_token: SecretStr = Field(min_length=32)

    cloudflare_account_id: str = Field(min_length=1)
    cloudflare_workers_ai_api_key: SecretStr = Field(min_length=1)

    # Shorter than the job's own limit (INGEST_TIMEOUT_SECONDS in app/jobs.py).
    ingest_deadline_seconds: int = 540
