"""Settings, read from the environment and .env. A missing one stops the program when it starts."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    db_host: str
    db_port: int = 5432
    db_name: str
    db_password: SecretStr = Field(min_length=1)

    api_token: SecretStr = Field(min_length=32)

    cloudflare_account_id: str = Field(min_length=1)
    cloudflare_workers_ai_api_key: SecretStr = Field(min_length=1)

    # docnalyze-api waits longer than this (IngestFile::REQUEST_TIMEOUT_SECONDS), so it never retries a file while an
    # earlier attempt can still save it.
    ingest_deadline_seconds: int = 540
