"""Settings, read from the environment and .env. A missing one stops the program when it starts."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    db_host: str
    db_port: int = 5432
    db_name: str


class Settings(DatabaseSettings):
    """What the API and the worker need."""

    db_app_password: SecretStr = Field(min_length=1)


class MigrationSettings(DatabaseSettings):
    """What the migrations need. Kept apart so the API and the worker can run without the owner's password."""

    db_owner_password: SecretStr = Field(min_length=1)
