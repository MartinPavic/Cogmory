from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="COGMORY_")

    env: Literal["dev", "test", "prod"] = "dev"
    database_url: str = "postgresql+psycopg://cogmory@localhost:5432/cogmory"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: list[str] = []
    cookie_secure: bool = True
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_root: Path = Path("/data/storage")
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    llm_provider: Literal["openai", "fake"] = "fake"
    llm_model: str = "set-me"
    embedding_provider: Literal["openai", "fake"] = "fake"
    embedding_model: str = "text-embedding-3-small"
    openai_api_key: SecretStr | None = None
    # USD per 1M input/output tokens
    llm_prices: dict[str, tuple[float, float]] = {}
    sentry_dsn: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
